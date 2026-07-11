"""
schema_map.py
--------------
Different PMs export project plans from different tools (MS Project, Smartsheet,
custom trackers). Column names drift ("End Date" vs "Finish", "RAG" vs "Schedule
Health"). This module defines a canonical schema and maps whatever headers are
present in a given workbook onto it, so the rest of the agent never has to care
which tool produced the file.

This is the main mechanism by which the agent "handles incomplete or messy data
gracefully": if a canonical field has no matching column in a given file, it is
simply marked unavailable and every downstream calculation degrades gracefully
(the RAG methodology doc explains how weights are redistributed when a signal
is missing).
"""

from __future__ import annotations
import re
from difflib import SequenceMatcher

# canonical_field -> list of header aliases we've seen in the wild, most exact first
CANONICAL_ALIASES = {
    "task_name":        ["Task Name", "Task", "Name"],
    "status":           ["Status"],
    "pct_complete":     ["% Complete", "Percent Complete", "PctComplete"],
    "start_date":       ["Start Date", "Start"],
    "end_date":         ["End Date", "Finish"],
    "baseline_start":   ["Baseline Start Date", "Baseline Start", "Baseline Start2"],
    "baseline_end":     ["Baseline End Date", "Baseline Finish", "Baseline Finish2"],
    "schedule_health":  ["Schedule Health"],
    "task_rag":         ["RAG", "RAG Status"],
    "at_risk":          ["At Risk?", "At Risk"],
    "on_hold":          ["On Hold?", "On Hold"],
    "not_applicable":   ["Not Applicable?", "Not Applicable", "N/A?"],
    "predecessors":     ["Predecessors"],
    "total_float":      ["Total Float"],
    "critical":         ["Critical ?", "Critical?", "Critical"],
    "variance":         ["Variance2", "Variance"],
    "status_comment":   ["Status Comment"],
    "comments":         ["Comments"],
    "description":      ["Description"],
    "owner":            ["Owner", "Assigned To", "OwnerShip"],
    "level":            ["Level", "Ancestors"],
    "duration":         ["Duration"],
    "priority":         ["Priority"],
    "budget_planned":   ["Budget Planned", "Planned Cost", "Budget", "Baseline Cost", "Planned Budget"],
    "budget_actual":    ["Budget Actual", "Actual Cost", "Actual Spend", "Cost to Date"],
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def build_column_map(headers: list) -> dict:
    """
    Given the literal header row of a sheet, return {canonical_field: header_string}
    for every canonical field we can confidently match. Unmatched canonical fields
    are simply absent from the returned dict (caller must handle with .get()).
    """
    norm_headers = {_norm(h): h for h in headers if h is not None}
    colmap = {}

    for canon, aliases in CANONICAL_ALIASES.items():
        match = None
        # 1) exact normalized match against known aliases
        for alias in aliases:
            if _norm(alias) in norm_headers:
                match = norm_headers[_norm(alias)]
                break
        # 2) fuzzy fallback: closest header by string similarity, only if decent match
        if match is None:
            best_ratio, best_header = 0.0, None
            for alias in aliases:
                na = _norm(alias)
                for nh, orig in norm_headers.items():
                    ratio = SequenceMatcher(None, na, nh).ratio()
                    if ratio > best_ratio:
                        best_ratio, best_header = ratio, orig
            if best_ratio >= 0.82:
                match = best_header
        if match is not None:
            colmap[canon] = match

    return colmap


def missing_fields(colmap: dict, required: list) -> list:
    return [f for f in required if f not in colmap]
