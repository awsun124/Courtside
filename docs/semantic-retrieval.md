# Local news retrieval pilot

This experiment compares Courtside's word-overlap scoring with local MiniLM embeddings. Each method sees the same saved article titles and descriptions. The expanded corpus adds structured player status rows from the NBA's official injury reports. The replay reuses the investigator's source restrictions and quarantine checks and the prediction worker's PDF parser.

Each query has a historical cutoff. Future publications are filtered out. For each player and matchup, the replay uses the latest eligible status row in the supplied reports. For example, Austin Reaves was questionable in the November 9 4:00 PM report and out in the 6:15 PM report. The two cases ask the same question at different cutoffs.

| Search | Nov. 9–10 pilot, 23 cases | Nov. 8 follow-up, 6 cases |
| --- | ---: | ---: |
| Word overlap, saved news | 4 | 0 |
| MiniLM, saved news | 4 | 0 |
| Word overlap, saved news plus NBA reports | 14 | 3 |
| MiniLM, saved news plus NBA reports | 22 | 6 |

A hit means at least one labeled source appeared in the top three. The pilot scored 197 eligible saved news records and 236 rows from three NBA reports. It included 18 cases whose labels point to official status rows and five saved-news controls. After the pilot, the follow-up added a fourth report with 96 rows and tested six official-status questions on a different date. The cases were authored from known evidence and favor testing injury-report coverage. The results measure retrieval on this sample. They do not establish general news performance, summary accuracy, or actual game participation.

## Reproduce

The case labels refer to row IDs in the original November 7–11 local SQLite snapshot at `artifacts/courtside.db`. Keep that snapshot for reruns. Replace the case labels if using a different database. The replay reads the database in read-only mode.

Install the optional model dependency in the local virtual environment and download the public weights once. The report URLs below are the pilot's source inputs.

```sh
.venv/bin/python -m pip install 'sentence-transformers==6.3.0'
mkdir -p artifacts/evals/semantic
HF_HOME="$PWD/artifacts/evals/semantic/hf" .venv/bin/python - <<'PY'
from sentence_transformers import SentenceTransformer

model = SentenceTransformer(
    'sentence-transformers/all-MiniLM-L6-v2',
    revision='1110a243fdf4706b3f48f1d95db1a4f5529b4d41',
    device='cpu',
)
model.save_pretrained('artifacts/evals/semantic/model')
PY

for stamp in 2026-11-09_04_00PM 2026-11-09_06_15PM 2026-11-10_02_00PM 2026-11-08_05_15PM; do
  curl -fSs "https://ak-static.cms.nba.com/referee/injury/Injury-Report_${stamp}.pdf" \
    -o "artifacts/evals/semantic/Injury-Report_${stamp}.pdf" || break
done
```

Run the replay offline. The JSON includes the top three source titles, links, and timestamps for every search.

```sh
HF_HUB_OFFLINE=1 .venv/bin/python -m courtside.evals.semantic_retrieval \
  --database artifacts/courtside.db \
  --reports artifacts/evals/semantic/Injury-Report_2026-11-09*.pdf \
            artifacts/evals/semantic/Injury-Report_2026-11-10*.pdf \
  --cases courtside/evals/semantic_retrieval_cases.json \
  --model artifacts/evals/semantic/model \
  --output artifacts/evals/semantic/results.json

HF_HUB_OFFLINE=1 .venv/bin/python -m courtside.evals.semantic_retrieval \
  --database artifacts/courtside.db \
  --reports artifacts/evals/semantic/Injury-Report_2026-11-08*.pdf \
  --cases courtside/evals/semantic_retrieval_followup_cases.json \
  --model artifacts/evals/semantic/model \
  --output artifacts/evals/semantic/followup-results.json
```

## Month expansion

Downloaded the NBA's 6 PM Eastern snapshot for each day from November 4 through December 3, 2026. All 30 PDFs parsed, yielding 3,359 status rows. The 26 new questions include 18 player-availability questions spread across the month and eight news questions from the saved SQLite snapshot. The news coverage in that snapshot is November 7–11.

| Search | Availability, 18 cases | Saved news, 8 cases | Total |
| --- | ---: | ---: | ---: |
| Word overlap, saved news | 0 | 6 | 6 |
| MiniLM, saved news | 0 | 7 | 7 |
| Word overlap, saved news plus NBA reports | 13 | 6 | 19 |
| MiniLM, saved news plus NBA reports | 17 | 7 | 24 |
| MiniLM, saved news plus NBA reports, scoped to the game date | 18 | 7 | 25 |

Before game-date scoping, 17 of 18 availability queries surfaced at least one report row for a different game date in the top three. With game-date scoping, that fell to zero. At query time this uses the existing investigator's date parser. A date resolved from the question filters NBA status rows only. The labeled date is used for analysis. Queries without a resolvable date keep the original ranking behavior.

The availability labels point to official snapshot rows, so the saved-news-only methods have no access to those labels. The comparison between the expanded keyword and MiniLM rows measures ranking with the same evidence available. The date-scoped result is a development replay on the same questions used to diagnose wrong-date matches. The saved news controls cover the local snapshot, so they tell us about that sample of eight questions.

Fetch the same public PDFs once using the production fetcher:

```sh
.venv/bin/python - <<'PY'
from datetime import date, timedelta
from pathlib import Path

from courtside.predictions.availability import REPORT_ROOT, fetch_pdf

folder = Path('artifacts/evals/semantic/month')
folder.mkdir(parents=True, exist_ok=True)
start = date(2026, 11, 4)
for offset in range(30):
    day = start + timedelta(days=offset)
    path = folder / f'Injury-Report_{day}_06_00PM.pdf'
    if path.exists():
        continue
    pdf = fetch_pdf(REPORT_ROOT + path.name)
    if pdf is None:
        raise SystemExit(f'Unable to download {path.name}')
    path.write_bytes(pdf)
PY
```

```sh
HF_HUB_OFFLINE=1 .venv/bin/python -m courtside.evals.semantic_retrieval \
  --database artifacts/courtside.db \
  --reports artifacts/evals/semantic/month/*.pdf \
  --cases courtside/evals/semantic_retrieval_month_cases.json \
  --model artifacts/evals/semantic/model \
  --scope-game-dates \
  --output artifacts/evals/semantic/month-date-scoped-results.json
```

Omit `--scope-game-dates` and use `month-results.json` as the output file to reproduce the original month comparison.

## All-topic news replay

The source corpus combines 470 eligible articles from a read-only export of Courtside's existing Postgres archive with 195 unique articles from the original SQLite snapshot. Canonical URLs deduplicate the snapshots, which provide 665 articles published from November 7 through December 3. The month of NBA report snapshots adds 3,359 player-status rows. The replay uses the same pretrained MiniLM checkpoint and resolves game dates from the question.

Hybrid search combines the first 20 candidates from keyword overlap and embedding similarity. Reciprocal rank fusion adds `1 / (60 + rank)` for each list that contains a candidate. The weights and candidate limits are the same for every topic.

The 60 new cases have 15 questions each about recaps, personnel, general news, and injuries. Personnel covers signings, rotations, coaching, and reported trade speculation. Eight of the injury labels point to official reports, and seven point to ordinary news coverage. The cases were written from known evidence before running the comparison. Each cutoff is two hours after the latest labeled source was published. This is a local retrieval benchmark with manually chosen source labels.

| Search | News alone, 60 cases | Same news plus NBA reports, 60 cases |
| --- | ---: | ---: |
| Keyword overlap | 30 | 35 |
| MiniLM | 39 | 46 |
| Keyword + MiniLM | 38 | 43 |

| Topic | Keyword overlap plus reports | MiniLM plus reports | Hybrid plus reports |
| --- | ---: | ---: | ---: |
| Recaps | 6/15 | 8/15 | 7/15 |
| Personnel | 10/15 | 12/15 | 11/15 |
| General news | 10/15 | 13/15 | 14/15 |
| Injuries | 9/15 | 13/15 | 11/15 |

MiniLM led overall. Hybrid led on general news and recovered two cases where keyword overlap hit and MiniLM missed on the expanded corpus. It also lost more hits on other questions. Results count a hit when a labeled source appears in the top three. Unlabeled articles may also answer some questions.

Run against the two local snapshots:

```sh
HF_HUB_OFFLINE=1 .venv/bin/python -m courtside.evals.semantic_retrieval \
  --database artifacts/evals/semantic/news-month.sqlite \
  --additional-database artifacts/courtside.db \
  --reports artifacts/evals/semantic/month/*.pdf \
  --cases courtside/evals/hybrid_news_cases.json \
  --model artifacts/evals/semantic/model \
  --scope-game-dates \
  --output artifacts/evals/semantic/hybrid-news-results.json
```

The Postgres export queried article records published from November 4 up to December 4. The ignored `news-month.sqlite` file contains the eligible saved text and labels reference its original article IDs. Each replay runs against the preserved local snapshot.

## Investigator integration

The investigator supports an optional `semantic_model_path` in its investigation settings. Set it to the absolute path of the locally saved MiniLM directory to try it. The standard settings use keyword search. The semantic backend uses saved titles and descriptions from eligible, dated, non-quarantined articles and excludes publications after the briefing cutoff. If the model cannot load or rank the articles, the investigator falls back to keyword search over those same eligible articles. The trace records the ranking method and the evidence IDs it surfaced.

The model loads from local files. Its article vectors are reused across search calls in one briefing. Citation validation, source restrictions, and the existing same-game availability checks still apply. The investigator continues to choose excerpts from each story's assigned evidence groups.

Replay a saved local briefing through both settings:

```sh
HF_HUB_OFFLINE=1 .venv/bin/python -m courtside.evals.replay_search \
  --database artifacts/courtside.db \
  --model artifacts/evals/semantic/model \
  --briefings 5 8 13 17 21 \
  --output artifacts/evals/semantic/briefing-replay.json
```

Across those five briefings, both methods produced the same 18 summaries and respected restrictions on the other 49 story appearances. The top matches changed on all 18 searched stories, and 15 had differences in retrieved evidence or retrieval order. Citations and conflict flags were identical, and the replay found no new automatic check failures. The saved briefings include repeated coverage. At this stage of the experiment, keyword search remained the daily default.

## Same-event summary expansion

The opt-in investigator now gives one newly retrieved article a chance to contribute a cited excerpt. A search match must pass source and date checks, match every original story article under the existing event matcher, and avoid likely duplicates and rumored additions. Game recaps require matching explicit scores. Injury reports require a shared, resolvable game date. Original sources keep retrieval priority. The supplemental article can add one complete excerpt under the existing limits. Its citation is logged separately from the ranked story sources.

Replaying the same five briefings produced two additional citations across the 18 completed summaries. The Knicks–Cavaliers recap gained the final score and leading player stats. The Lakers–Hawks recap gained Luka Dončić's individual stat line. The other 16 summaries and all conflict flags stayed the same. All 49 restricted story appearances stayed restricted, and the replay found no new automatic check failures. This was a review of the supplemental details against saved sources.

Use the same replay command with `--output artifacts/evals/semantic/briefing-expansion-replay.json` to save the comparison.

## Daily collection

The daily GitHub Actions worker enables semantic search on every run. It installs the CPU model dependencies, caches the pinned MiniLM weights, and verifies the model before collecting news. Collection then loads the weights offline. If setup fails, the worker logs a warning and collects using keyword search. The investigator also falls back to keywords if ranking fails. Saved search traces identify the method used.

The worker sets `COURTSIDE_SEMANTIC_MODEL_PATH` for the collection process. An explicit investigator settings file is used as supplied, which keeps local replay and regression comparisons reproducible.
