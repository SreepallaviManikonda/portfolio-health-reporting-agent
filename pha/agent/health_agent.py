"""
health_agent.py
-----------------
Core engine: reads a project plan workbook, computes signals across the six
dimensions defined in rag_methodology.md, rolls them into a weighted composite
score, maps that score (plus hard override rules) to a RAG status, and returns
a structured result the reasoning layer / report writer can consume.

Design principle: every dimension is optional. If the data needed for a
dimension isn't present (e.g. no budget columns), that dimension is marked
`available: False` and its weight is redistributed proportionally across the
dimensions that ARE available. The agent always produces a status - it never
blocks on missing data - but it is transparent in the output about what it
could and could not see.
"""

from __future__ import annotations
import datetime as dt
import re
from dataclasses import dataclass, field

import openpyxl

from schema_map import build_column_map

TODAY = dt.date.today()

BLOCKER_KEYWORDS = [
    "blocked", "blocker", "delay", "delayed", "pending", "impacted", "impact",
    "issue", "risk", "escalate", "escalation", "concern", "waiting on",
    "on hold", "hold", "dependency", "not received", "yet to receive",
    "tbd", "no response", "reschedul", "slip", "overdue", "gap", "open item",
]
POSITIVE_KEYWORDS = [
    "completed", "covered", "closed", "resolved", "on track", "signed off",
    "sign off received", "approved", "no issues", "confirmed", "done",
]

DIMENSION_WEIGHTS = {
    "schedule": 0.30,
    "milestones": 0.25,
    "blockers": 0.20,
    "sentiment": 0.15,
    "budget": 0.10,
}


@dataclass
class Signal:
    name: str
    available: bool
    score: float          # 0 (worst) - 100 (best), meaningful only if available
    evidence: list = field(default_factory=list)   # human-readable evidence strings
    raw: dict = field(default_factory=dict)         # supporting numbers


def _to_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    return None


def _keyword_hits(text: str, keywords: list) -> list:
    if not text:
        return []
    t = str(text).lower()
    return [k for k in keywords if k in t]


def read_summary_sheet(wb) -> dict:
    """Reads the optional 'Summary' sheet (Field, Value pairs) if present."""
    if "Summary" not in wb.sheetnames:
        return {}
    ws = wb["Summary"]
    out = {}
    for row in ws.iter_rows(values_only=True):
        if not row or row[0] is None:
            continue
        key, val = row[0], (row[1] if len(row) > 1 else None)
        out[str(key).strip()] = val
    return out


def read_comments_sheet(wb) -> list:
    """Reads freeform stakeholder comments sheet if present. Tolerant of layout."""
    if "Comments" not in wb.sheetnames:
        return []
    ws = wb["Comments"]
    comments = []
    for row in ws.iter_rows(values_only=True):
        if not row:
            continue
        vals = [v for v in row if v is not None and str(v).strip()]
        if len(vals) >= 2:
            # Heuristic: (row-ref, comment text, author, timestamp)
            text = vals[1] if len(vals) > 1 else vals[0]
            comments.append({
                "ref": vals[0] if vals else None,
                "text": text,
                "author": vals[2] if len(vals) > 2 else None,
                "timestamp": vals[3] if len(vals) > 3 else None,
            })
    return comments


def find_task_sheet(wb):
    """The task sheet is whichever sheet isn't Summary/Comments and has the most rows."""
    candidates = [s for s in wb.sheetnames if s not in ("Summary", "Comments")]
    if not candidates:
        candidates = wb.sheetnames
    best = max(candidates, key=lambda s: wb[s].max_row)
    return wb[best]


def parse_tasks(ws, colmap: dict) -> list:
    headers = [c.value for c in ws[1]]
    tasks = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        d = dict(zip(headers, row))
        if all(v is None for v in d.values()):
            continue
        t = {}
        for canon, header in colmap.items():
            t[canon] = d.get(header)
        tasks.append(t)
    return tasks


# ---------------------------------------------------------------------------
# Dimension calculators
# ---------------------------------------------------------------------------

def score_schedule(summary: dict, tasks: list, colmap: dict) -> Signal:
    evidence, raw = [], {}
    have_task_dates = "end_date" in colmap and "status" in colmap
    have_summary = bool(summary)

    if not have_task_dates and not have_summary:
        return Signal("schedule", False, 0, ["No date or status fields found."])

    sub_scores = []

    # Project-level expected-vs-actual completion (if Summary sheet present)
    start = _to_date(summary.get("Project Start Date"))
    end = _to_date(summary.get("Project End Date"))
    pct = summary.get("% Complete")
    if start and end and isinstance(pct, (int, float)) and end > start:
        total_days = (end - start).days
        elapsed = max(0, (TODAY - start).days)
        expected_pct = min(1.0, elapsed / total_days) if total_days else 1.0
        gap = expected_pct - pct
        raw["expected_pct_complete"] = round(expected_pct, 3)
        raw["actual_pct_complete"] = round(pct, 3)
        raw["schedule_gap_pts"] = round(gap * 100, 1)
        # gap of 0 -> 100 pts; gap of 0.30 (30 points behind) or more -> 0 pts
        sub_scores.append(max(0.0, 100 - (gap * 100 / 0.30) * 100) if gap > 0 else 100.0)
        if gap > 0.05:
            evidence.append(
                f"Project is {round(gap*100,1)} points behind where elapsed time implies it "
                f"should be ({round(pct*100,1)}% complete vs. an expected ~{round(expected_pct*100,1)}%)."
            )
        else:
            evidence.append(
                f"Actual completion ({round(pct*100,1)}%) is in line with or ahead of the "
                f"time-elapsed expectation (~{round(expected_pct*100,1)}%)."
            )

    # Task-level overdue count
    if have_task_dates:
        overdue = []
        for t in tasks:
            end_d = _to_date(t.get("end_date"))
            status = str(t.get("status") or "").lower()
            p = t.get("pct_complete")
            if end_d and end_d < TODAY and status not in ("completed", "not applicable") and (p is None or p < 1):
                overdue.append(t)
        raw["overdue_task_count"] = len(overdue)
        raw["total_task_count"] = len(tasks)
        overdue_ratio = len(overdue) / len(tasks) if tasks else 0
        sub_scores.append(max(0.0, 100 - overdue_ratio * 400))  # 25% overdue -> 0
        if overdue:
            sample = ", ".join(str(t.get("task_name")) for t in overdue[:3] if t.get("task_name"))
            evidence.append(
                f"{len(overdue)} task(s) are past their end date without being marked complete"
                + (f" (e.g. {sample})." if sample else ".")
            )

    if summary.get("Schedule Health"):
        evidence.append(f"Tool-reported project Schedule Health flag: {summary.get('Schedule Health')}.")

    if not sub_scores:
        return Signal("schedule", False, 0, ["Insufficient schedule data to score."])

    return Signal("schedule", True, sum(sub_scores) / len(sub_scores), evidence, raw)


def score_milestones(tasks: list, colmap: dict) -> Signal:
    if "level" not in colmap and "duration" not in colmap:
        return Signal("milestones", False, 0, ["No level/duration field to identify milestones."])

    milestones = []
    for t in tasks:
        lvl = t.get("level")
        dur = t.get("duration")
        is_milestone = False
        try:
            if lvl is not None and int(lvl) <= 1:
                is_milestone = True
        except (TypeError, ValueError):
            pass
        if dur in (0, "0", "0d"):
            is_milestone = True
        if is_milestone:
            milestones.append(t)

    if not milestones:
        return Signal("milestones", False, 0, ["No milestone-level rows identified."])

    behind, evidence = [], []
    for m in milestones:
        health = str(m.get("schedule_health") or m.get("task_rag") or "").lower()
        end_d = _to_date(m.get("end_date"))
        status = str(m.get("status") or "").lower()
        overdue = end_d and end_d < TODAY and status not in ("completed", "not applicable")
        if health == "red" or overdue:
            behind.append(m)

    ratio = len(behind) / len(milestones)
    score = max(0.0, 100 - ratio * 150)
    raw = {"milestone_count": len(milestones), "milestones_behind": len(behind)}
    if behind:
        names = ", ".join(str(m.get("task_name")) for m in behind[:4] if m.get("task_name"))
        evidence.append(f"{len(behind)} of {len(milestones)} milestones/phases are flagged Red or overdue"
                         + (f": {names}." if names else "."))
    else:
        evidence.append(f"All {len(milestones)} tracked milestones/phases are currently on track.")
    return Signal("milestones", True, score, evidence, raw)


def score_blockers(tasks: list, colmap: dict) -> Signal:
    text_fields = [f for f in ("status_comment", "comments", "description") if f in colmap]
    have_flags = "at_risk" in colmap or "on_hold" in colmap
    if not text_fields and not have_flags:
        return Signal("blockers", False, 0, ["No comment/flag fields found."])

    hits, on_hold_ct, at_risk_ct = [], 0, 0
    for t in tasks:
        text = " ".join(str(t.get(f)) for f in text_fields if t.get(f))
        kws = _keyword_hits(text, BLOCKER_KEYWORDS)
        if kws:
            clean_name = re.sub(r"\s+", " ", str(t.get("task_name") or "")).strip()
            hits.append((clean_name, kws[:3]))
        if str(t.get("on_hold") or "").lower() in ("yes", "true", "y", "1"):
            on_hold_ct += 1
        if str(t.get("at_risk") or "").lower() in ("yes", "true", "y", "1", "high"):
            at_risk_ct += 1

    total = len(tasks) if tasks else 1
    blocker_ratio = len(hits) / total
    score = max(0.0, 100 - blocker_ratio * 250 - on_hold_ct * 5 - at_risk_ct * 5)
    score = max(0.0, min(100.0, score))

    evidence = []
    if hits:
        examples = "; ".join(f"'{n}' ({', '.join(k)})" for n, k in hits[:4] if n)
        evidence.append(f"{len(hits)} task(s) contain blocker/risk language in comments"
                         + (f", e.g. {examples}." if examples else "."))
    if on_hold_ct:
        evidence.append(f"{on_hold_ct} task(s) are flagged On Hold.")
    if at_risk_ct:
        evidence.append(f"{at_risk_ct} task(s) are flagged At Risk.")
    if not evidence:
        evidence.append("No blocker language or risk flags detected in task-level data.")

    raw = {"tasks_with_blocker_language": len(hits), "on_hold_count": on_hold_ct, "at_risk_count": at_risk_ct}
    return Signal("blockers", True, score, evidence, raw)


def score_sentiment(comments: list) -> Signal:
    if not comments:
        return Signal("sentiment", False, 0, ["No stakeholder comment log found (Comments sheet empty/absent)."])

    neg, pos = 0, 0
    flagged = []
    for c in comments:
        text = str(c.get("text") or "")
        n_hits = _keyword_hits(text, BLOCKER_KEYWORDS)
        p_hits = _keyword_hits(text, POSITIVE_KEYWORDS)
        if n_hits:
            neg += 1
            flagged.append(text.strip())
        elif p_hits:
            pos += 1

    total = len(comments)
    neg_ratio = neg / total
    score = max(0.0, 100 - neg_ratio * 150)
    evidence = [f"{total} stakeholder comment(s) logged this period; {neg} read as negative/at-risk, {pos} as positive/neutral-resolved."]
    if flagged:
        sample = flagged[0]
        sample = (sample[:140] + "...") if len(sample) > 140 else sample
        evidence.append(f'Representative comment: "{sample}"')
    raw = {"total_comments": total, "negative_comments": neg, "positive_comments": pos}
    return Signal("sentiment", True, score, evidence, raw)


def score_budget(summary: dict, tasks: list, colmap: dict) -> Signal:
    planned = summary.get("Budget Planned") or summary.get("Planned Budget")
    actual = summary.get("Budget Actual") or summary.get("Actual Spend")
    if "budget_planned" not in colmap and "budget_actual" not in colmap and not (planned and actual):
        return Signal("budget", False, 0, ["No budget/cost columns present in this project plan export."])
    # placeholder path for when budget columns DO exist in a future file
    try:
        planned = float(planned)
        actual = float(actual)
        burn_ratio = actual / planned if planned else 1
        score = max(0.0, 100 - max(0, burn_ratio - 1) * 200)
        evidence = [f"Budget burn: {round(burn_ratio*100,1)}% of planned budget consumed."]
        return Signal("budget", True, score, evidence, {"planned": planned, "actual": actual})
    except (TypeError, ValueError):
        return Signal("budget", False, 0, ["Budget fields present but not numeric/parseable."])


# ---------------------------------------------------------------------------
# Composite + RAG mapping
# ---------------------------------------------------------------------------

def composite_rag(signals: dict, summary: dict) -> dict:
    available = {k: s for k, s in signals.items() if s.available}
    if not available:
        return {"rag": "Amber", "score": None, "reason": "No usable signals found; defaulting to Amber for manual review."}

    total_weight = sum(DIMENSION_WEIGHTS[k] for k in available)
    weighted = sum(s.score * DIMENSION_WEIGHTS[k] for k, s in available.items())
    composite = weighted / total_weight

    rag = "Green" if composite >= 75 else ("Amber" if composite >= 50 else "Red")

    # Hard override rules
    overrides = []
    at_risk = str(summary.get("At Risk") or "").lower()
    sched_health = str(summary.get("Schedule Health") or "").lower()
    if "milestones" in available and available["milestones"].raw.get("milestones_behind", 0) >= 2 and rag == "Green":
        rag = "Amber"
        overrides.append("2+ milestones behind schedule forces at least Amber.")
    if at_risk == "high" and sched_health == "red":
        rag = "Red"
        overrides.append("Tool-reported At-Risk=High and Schedule Health=Red both present -> forced Red.")

    return {
        "rag": rag,
        "score": round(composite, 1),
        "weights_used": {k: DIMENSION_WEIGHTS[k] for k in available},
        "overrides_applied": overrides,
    }


def analyze_workbook(path: str) -> dict:
    wb = openpyxl.load_workbook(path, data_only=True)
    summary = read_summary_sheet(wb)
    comments = read_comments_sheet(wb)
    task_ws = find_task_sheet(wb)
    headers = [c.value for c in task_ws[1]]
    colmap = build_column_map(headers)
    tasks = parse_tasks(task_ws, colmap)

    signals = {
        "schedule": score_schedule(summary, tasks, colmap),
        "milestones": score_milestones(tasks, colmap),
        "blockers": score_blockers(tasks, colmap),
        "sentiment": score_sentiment(comments),
        "budget": score_budget(summary, tasks, colmap),
    }
    verdict = composite_rag(signals, summary)

    project_name = summary.get("Project Name")
    if not project_name or not str(project_name).strip():
        import os as _os
        # Prefer the filename over a generic sheet title like "Project Plan" -
        # the Summary sheet's Project Name field was left blank in the source file.
        project_name = _os.path.splitext(_os.path.basename(path))[0].replace("_", " ")

    return {
        "project_name": project_name or task_ws.title,
        "source_file": path,
        "report_date": TODAY.isoformat(),
        "project_manager": summary.get("Project Manager"),
        "summary_fields": {k: (v.isoformat() if isinstance(v, (dt.date, dt.datetime)) else v)
                            for k, v in summary.items()},
        "task_count": len(tasks),
        "columns_detected": colmap,
        "columns_missing": [f for f in CANONICAL_REQUIRED if f not in colmap],
        "signals": {k: {
            "available": s.available, "score": round(s.score, 1) if s.available else None,
            "evidence": s.evidence, "raw": s.raw,
        } for k, s in signals.items()},
        "verdict": verdict,
    }


CANONICAL_REQUIRED = ["task_name", "status", "pct_complete", "start_date", "end_date"]
