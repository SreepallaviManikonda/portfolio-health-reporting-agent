# Project Health Reporting Agent

Automated RAG status and plain-English health reporting for Professional Services projects,
built and tested against two real (anonymized-in-place) client implementation plans.

## What's in this submission

```
rag_methodology.md            Phase 1 - one-page RAG framework (read this first)
agent/
  schema_map.py               Canonical field mapping - handles inconsistent column names
  health_agent.py             Core parser + 5-dimension scoring engine + RAG rules
  llm_narrative.py            Plain-English reasoning (Claude-powered, with deterministic fallback)
  run_weekly.py               CLI entrypoint + scheduling instructions
sample_data/                  The two provided project plans, used as test input
outputs/weekly/               Sample weekly outputs (JSON + Markdown) for both projects
presentation/
  build_deck.js               Generates the executive deck (pptxgenjs)
  Monthly_Executive_Update.pptx   Phase 3 deliverable - 6 slides
requirements.txt
README.md                     This file
```

## Quick start

```bash
pip install -r requirements.txt --break-system-packages

# Run over one or more plans (accepts files, globs, or a folder):
python agent/run_weekly.py sample_data --out outputs/weekly

# Optional: enable LLM-polished narratives instead of the deterministic template
export ANTHROPIC_API_KEY=sk-...
python agent/run_weekly.py sample_data --out outputs/weekly
```

Each run prints a one-line RAG summary per project and writes a `.json` snapshot + a
readable `.md` report per project into the output folder, plus an `index_<date>.json`
that lists every project processed that run (useful for piping into a dashboard or
Slack digest later).

**Weekly scheduling** — three options, documented in the docstring of `run_weekly.py`:
1. OS cron (Linux/macOS) — one-line crontab entry.
2. Windows Task Scheduler — weekly trigger calling the same command.
3. `python run_weekly.py sample_data --out outputs/weekly --loop` — an in-process loop
   (needs the optional `schedule` package) if you don't want to touch the OS scheduler.

## Design decisions

**Why a rules engine + optional LLM, not an LLM end-to-end.**
The RAG status itself is computed by deterministic code (`health_agent.py`), not by
asking a language model to "decide" a color. That's intentional: a status that changes
because an LLM phrased a prompt differently on Tuesday is not something a PM can defend
to a VP. The LLM's only job (`llm_narrative.py`) is to turn already-computed evidence
into a clean paragraph — it is explicitly instructed not to invent numbers, and if no
API key is configured it never runs at all; a deterministic template produces the same
structure. This also means the agent has **zero external dependency for its core
function** — it works fully offline, which matters for a weekly automated job.

**Why schema mapping instead of hardcoded column names.**
The two sample files use genuinely different schemas (`Project_Plan_B.xlsx` has no
`Level` column and calls it `Ancestors`; `S2P_Project.xlsx` has both `Level` and
`Ancestors`, plus an extra `RAG` column the source tool already computes). Real PM
exports will keep drifting like this. `schema_map.py` matches on a wide alias list
per canonical field and only falls back to fuzzy string matching as a last resort, so
the agent is resilient to header renames without silently mismapping unrelated columns.

**How "messy or incomplete data" is actually handled**, concretely:
- Missing columns → that scoring dimension is marked `available: False`, its evidence
  says why, and its weight is redistributed across the dimensions that do have data
  (see `rag_methodology.md`). Neither sample file has budget/cost columns, and both
  reports show this transparently rather than guessing a number.
- Blank `Project Name` in the Summary sheet → falls back to the filename rather than a
  generic sheet title.
- `NaT`/`None` dates, non-numeric variance fields, stray `#REF`/`#UNPARSEABLE` cells from
  the source tool → every date/number is defensively parsed and simply excluded from
  that calculation rather than raising, so one bad cell doesn't crash a 500-row plan.
- Comments sheet with an inconsistent number of populated columns per row → parsed
  positionally with a tolerant heuristic instead of assuming a fixed column count.

**Why five dimensions instead of the six suggested in the prompt.** Budget burn is
supported in full (`score_budget()`) but reports `N/A` on both sample files because
neither export includes cost data — this is called out explicitly in the methodology
doc as a documented assumption, not silently dropped.

## Sample outputs (already generated, see `outputs/weekly/`)

| Project | RAG | Score | Primary driver |
|---|---|---|---|
| Project Plan B (Zycus–UniSan S2P) | 🔴 Red | 61.0 | Schedule — 18 pts behind time-elapsed expectation; Training/Hypercare phases flagged Red |
| S2P Project (Outokumpu) | 🟡 Amber | 73.8 | Blockers — pending sign-offs / "TBD" items surfacing in integration workshops |

## Phase 3 — executive presentation

`presentation/Monthly_Executive_Update.pptx` (6 slides) was generated from the two
weekly outputs above using `presentation/build_deck.js`. It intentionally does **not**
just restate each project's status one after another — slide 3 and 4 look across both
projects for the shared pattern (late-stage sign-off bottlenecks) rather than
summarizing each project in isolation, per the assignment brief. Regenerate it with:

```bash
cd presentation && node build_deck.js
```

## Extending this to a real production rollout

- Swap `openpyxl` file reads for whatever your PM tool's API/export webhook provides;
  `schema_map.py` and the scoring functions don't care where the rows came from.
- The JSON output from each run is designed to be dashboard-ready (Looker/PowerBI/
  a simple internal web app) without re-parsing Markdown.
- Add a Slack/email step to `run_weekly.py`'s `run()` function to push the one-line
  summary automatically once RAG status changes week-over-week (the `index_<date>.json`
  files make diffing trivial).
