# RAG Methodology — Project Health Reporting Agent

## Objective
Turn a raw project plan export into a defensible Red/Amber/Green status plus a plain-English
explanation, without a PM having to interpret it for leadership first.

## The five signals

| Signal | What it measures | How it's computed | Weight |
|---|---|---|---|
| **Schedule** | Are we behind the clock? | Compares actual `% Complete` to the completion rate implied by elapsed time (`(today − start) / (end − start)`), plus a count of tasks past their `End Date` that aren't marked Complete. | 30% |
| **Milestones** | Are the load-bearing checkpoints slipping? | Rows at outline level ≤1 or with zero duration are treated as milestones/phases. % flagged Red or overdue (past due, not complete) drives the score. | 25% |
| **Blockers** | Are there named obstacles? | Keyword scan (`blocked`, `delay`, `pending`, `on hold`, `escalate`, `TBD`, etc.) over `Status Comment` / `Comments` / `Description` fields, plus `At Risk?` / `On Hold?` flags. | 20% |
| **Stakeholder sentiment** | What are people actually saying? | Same keyword approach applied to the freeform Comments log (separate sheet of dated PM/stakeholder notes), scored by ratio of negative-reading to total comments. | 15% |
| **Budget burn** | Are we overspending? | `Actual / Planned` cost, when cost columns exist. | 10% |

Each signal produces a 0–100 sub-score. The composite score is the weighted average of
**whichever signals had usable data**, with weights re-normalized across the available
signals — a project with no budget columns is scored on the remaining four signals at their
relative proportions, not penalized for a column that was never populated.

## Score → status

| Composite score | Status |
|---|---|
| ≥ 75 | 🟢 Green |
| 50–74 | 🟡 Amber |
| < 50 | 🔴 Red |

## Override rules (hard gates that can move the status regardless of score)
1. **2+ milestones flagged Red/overdue** → status can be no better than Amber.
2. **Tool-reported `At Risk? = High` AND `Schedule Health = Red` both present** → forced Red.

These exist because a single very-bad signal (a missed go-live milestone, a project the PM has
already flagged high-risk) shouldn't get diluted into a passable average by four other
so-so scores.

## Assumptions about the data
- Project plans arrive as Excel exports from whatever PM tool is in use (MS Project, Smartsheet,
  custom trackers), so **column names are not standardized**. The agent maps a wide alias list
  onto a canonical schema (`schema_map.py`) and degrades a signal to "unavailable" rather than
  guessing when a needed column truly isn't there.
- "Milestone" isn't a labeled field in either sample file, so it's inferred from outline level /
  zero duration. This is a reasonable proxy but should be confirmed with each PM tool's actual
  milestone flag if one exists.
- No cost/budget columns exist in either sample file — Budget is always reported `N/A` here, and
  its weight is redistributed. The scoring code fully supports budget columns the moment a plan
  includes them.
- Sentiment is scored via a blocker/positive keyword lexicon rather than a full NLP sentiment
  model, favoring transparency (every score traces to a quoted phrase) over subtlety.
- "Today" is the date the agent runs — schedule expectations are computed relative to actual
  run date, so historical re-runs will reflect a different expected-completion baseline than a
  live weekly run.
