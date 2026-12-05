"""Replay local evidence searches against a dated news and injury-report corpus."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from courtside.investigation import EvidenceTools, availability_game_date, evidence_id, publication_time
from courtside.predictions.availability import EASTERN, REPORT_ROOT, parse_report
from courtside.stories import clean_text


def load_news(database, prefix='news'):
    with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as connection:
        rows = connection.execute('SELECT id, article_json FROM articles ORDER BY id').fetchall()
    articles = [(row_id, json.loads(raw)) for row_id, raw in rows]
    tools = EvidenceTools({'articles': [article for _, article in articles], 'stories': []},
                          {'candidates': []}, None)
    documents = {}
    for row_id, article in articles:
        if article.get('decision') == 'excluded' or article.get('investigation_allowed') is False:
            continue
        material = tools.retrieve_material(evidence_id(article['url']))
        published = publication_time(material['published_at'])
        if not published or material['quarantined']:
            continue
        documents[f'{prefix}:{row_id}'] = dict(article, published_at=published.isoformat(),
                                              text=article['title'] + ' ' + (article.get('description') or ''))
    return documents


def load_reports(paths):
    documents = {}
    for path in paths:
        stamp = path.stem.removeprefix('Injury-Report_')
        published = datetime.strptime(stamp, '%Y-%m-%d_%I_%M%p').replace(tzinfo=EASTERN)
        report = parse_report(path.read_bytes(), published.isoformat())
        url = REPORT_ROOT + path.name
        for row in report['entries']:
            last, first = row['name'].rsplit(',', 1)
            title = f"{first.strip()} {last}: {row['status']} for {row['matchup']} on {row['date']}."
            player_game = (row['name_key'], row['matchup'], row['date'])
            document_id = ':'.join(('nba', stamp, *player_game))
            documents[document_id] = dict(
                title=title, text=title, url=url, publisher_name='NBA',
                published_at=published.isoformat(), player_game=player_game,
            )
    return documents


def available_ids(documents, as_of, game_date=None):
    visible = {}
    latest = {}
    for doc_id, document in documents.items():
        published = publication_time(document['published_at'])
        if published > as_of:
            continue
        if 'player_game' in document:
            key = document['player_game']
            if game_date is not None and key[2] != game_date:
                continue
            latest[key] = max(published, latest.get(key, published))
        visible[doc_id] = published
    return [
        doc_id for doc_id, published in visible.items()
        if published == latest.get(documents[doc_id].get('player_game'), published)
    ]


def lexical_search(documents, query, eligible, limit=3):
    words = set(clean_text(query).split())
    matches = []
    for doc_id in eligible:
        document = documents[doc_id]
        overlap = len(words & set(clean_text(document['text']).split()))
        if overlap:
            matches.append((-overlap, evidence_id(document['url']), doc_id))
    return [doc_id for _, _, doc_id in sorted(matches)[:limit]]


def hybrid_search(lexical, semantic):
    scores = {}
    for ranking in (lexical, semantic):
        for rank, doc_id in enumerate(ranking[:20], start=1):
            scores[doc_id] = scores.get(doc_id, 0) + 1 / (60 + rank)
    return sorted(scores, key=lambda doc_id: (-scores[doc_id], doc_id))[:3]


def run(model, news, reports, cases, *, scope_game_dates=False):
    documents = news | reports
    vectors = model.encode(
        [document['text'] for document in documents.values()] + [case['query'] for case in cases],
        normalize_embeddings=True,
    )
    queries = vectors[len(documents):]
    positions = {doc_id: index for index, doc_id in enumerate(documents)}
    results = []
    for case, query_vector in zip(cases, queries, strict=True):
        as_of = publication_time(case['as_of'])
        if as_of is None:
            raise ValueError(f"{case['id']}: as_of must include a timezone")
        game_date = None
        if scope_game_dates:
            resolved = availability_game_date(case['query'], as_of.astimezone(EASTERN))
            if resolved is not None:
                game_date = resolved.isoformat()
        eligible = available_ids(documents, as_of, game_date)
        expected = set(case['expected'])
        if not expected or not expected <= set(eligible):
            raise ValueError(f"{case['id']}: expected evidence is missing, stale, or in the future")
        eligible_news = [doc_id for doc_id in eligible if doc_id in news]
        scores = vectors[:len(documents)] @ query_vector
        ranked = sorted(eligible, key=lambda doc_id: (-scores[positions[doc_id]], doc_id))
        semantic_news = [doc_id for doc_id in ranked if doc_id in news]
        lexical_news = lexical_search(news, case['query'], eligible_news, limit=20)
        lexical_all = lexical_search(documents, case['query'], eligible, limit=20)
        rankings = {
            'lexical_news': lexical_news[:3],
            'semantic_news': semantic_news[:3],
            'hybrid_news': hybrid_search(lexical_news, semantic_news),
            'lexical_news_plus_reports': lexical_all[:3],
            'semantic_news_plus_reports': ranked[:3],
            'hybrid_news_plus_reports': hybrid_search(lexical_all, ranked),
        }
        results.append(dict(case, methods={
            method: {
                'hit': bool(expected.intersection(ids)),
                'top_three': [dict(id=doc_id, **{
                    key: documents[doc_id][key] for key in ('title', 'url', 'published_at')
                }) for doc_id in ids],
            }
            for method, ids in rankings.items()
        }))
    return {
        'news_documents': len(news), 'report_rows': len(reports), 'cases': len(cases),
        'hits_at_3': {
            method: sum(result['methods'][method]['hit'] for result in results)
            for method in results[0]['methods']
        },
        'results': results,
    }


def main():
    from sentence_transformers import SentenceTransformer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--additional-database', type=Path,
                        help='Add unique articles from a second SQLite snapshot')
    parser.add_argument('--reports', required=True, nargs='+', type=Path)
    parser.add_argument('--cases', required=True, type=Path)
    parser.add_argument('--model', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--scope-game-dates', action='store_true',
                        help='Filter injury rows by the game date resolved from the query')
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text())
    if not cases:
        parser.error('At least one labeled case is required')
    model = SentenceTransformer(str(args.model.resolve()), local_files_only=True, device='cpu')
    news = load_news(args.database)
    if args.additional_database:
        seen = {evidence_id(article['url']) for article in news.values()}
        for doc_id, article in load_news(args.additional_database, prefix='local').items():
            key = evidence_id(article['url'])
            if key not in seen:
                news[doc_id] = article
                seen.add(key)
    report = run(model, news, load_reports(args.reports), cases,
                 scope_game_dates=args.scope_game_dates)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(f"{report['cases']} cases, {report['news_documents']} news documents, {report['report_rows']} report rows")
    print(json.dumps(report['hits_at_3'], indent=2))


if __name__ == '__main__':
    main()
