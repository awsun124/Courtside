"""Replay saved briefings through the keyword and semantic investigators."""

import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .production import evaluate_saved
from ..investigate import add_investigations
from ..investigation import InvestigationSettings
from ..storage import read_briefings, read_run


def replay(database, model, briefing_ids):
    history = read_briefings(database, 'live', limit=100)
    by_id = {briefing['briefing_id']: index for index, briefing in enumerate(history)}
    settings = InvestigationSettings()
    comparisons = []
    with TemporaryDirectory() as folder:
        configs = {method: Path(folder) / f'{method}.json' for method in ('keyword', 'semantic')}
        configs['keyword'].write_text(json.dumps(asdict(settings)))
        configs['semantic'].write_text(json.dumps(asdict(replace(settings, semantic_model_path=str(model.resolve())))))
        for briefing_id in briefing_ids:
            index = by_id[briefing_id]
            briefing = history[index]
            previous = history[index + 1:index + 4]
            result = read_run(database, briefing['processing_run_id'])
            if result is None:
                raise ValueError(f'Briefing {briefing_id} is missing its saved source run')
            versions = {}
            for method, config in configs.items():
                output = add_investigations(result, deepcopy(briefing), previous, settings_file=config)
                versions[method] = evaluate_saved(output, result)
            stories = []
            for keyword, semantic in zip(versions['keyword']['stories'], versions['semantic']['stories'], strict=True):
                if keyword['id'] != semantic['id']:
                    raise ValueError('Replay changed the briefing story order')
                row = {'id': keyword['id'], 'title': keyword['title']}
                for method, story in [('keyword', keyword), ('semantic', semantic)]:
                    record = story['investigation']
                    search = next((step for step in record.get('activity', []) if step['tool'] == 'search_articles'), {})
                    row[method] = dict(
                        status=record.get('status'), summary=story['summary'], conflict=story['conflict'],
                        search_method=search.get('search_method'), matches=search.get('matched_evidence_ids', []),
                        supplemental_evidence_id=record.get('supplemental_evidence_id'),
                        retrieved=[ref['evidence_id'] for ref in record.get('evidence_references', [])],
                        failed_checks=[name for name, passed in story['checks'].items() if not passed],
                    )
                stories.append(row)
            comparisons.append(dict(briefing_id=briefing_id, stories=stories,
                                    elapsed_seconds={method: version['elapsed_seconds'] for method, version in versions.items()}))

    rows = [row for comparison in comparisons for row in comparison['stories']]
    return dict(comparisons=comparisons, counts=dict(
        stories=len(rows),
        statuses={method: dict(Counter(row[method]['status'] for row in rows)) for method in configs},
        search_methods={method: dict(Counter(row[method]['search_method'] or 'not_run' for row in rows)) for method in configs},
        changed_ranked_matches=sum(row['keyword']['matches'] != row['semantic']['matches'] for row in rows),
        changed_retrieved_evidence=sum(row['keyword']['retrieved'] != row['semantic']['retrieved'] for row in rows),
        changed_summaries=sum(row['keyword']['summary'] != row['semantic']['summary'] for row in rows),
        supplemental_citations=sum(
            any(citation['evidence_id'] == row['semantic']['supplemental_evidence_id']
                for citation in (row['semantic']['summary'] or {}).get('citations', [])) for row in rows
        ),
        changed_conflict_flags=sum(row['keyword']['conflict'] != row['semantic']['conflict'] for row in rows),
        new_automatic_failures=sum(bool(set(row['semantic']['failed_checks']) - set(row['keyword']['failed_checks'])) for row in rows),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--model', required=True, type=Path)
    parser.add_argument('--briefings', required=True, nargs='+', type=int)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error('The local briefing database must exist')
    report = replay(args.database, args.model, args.briefings)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report['counts'], indent=2))


if __name__ == '__main__':
    main()
