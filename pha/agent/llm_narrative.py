"""
llm_narrative.py
------------------
Turns the structured signal output from health_agent.py into a plain-English
paragraph a PM/VP can read without decoding scores.

Two modes:
  1. LLM mode (preferred): if ANTHROPIC_API_KEY is set in the environment and
     the `anthropic` package is installed, calls Claude to write a tight,
     evidence-grounded narrative. The prompt hands Claude ONLY the computed
     evidence strings (never raw spreadsheet rows), so it cannot invent
     numbers that weren't already calculated deterministically - it is
     writing prose over facts, not generating facts.
  2. Template mode (fallback, always works, zero dependencies/cost): builds
     the same narrative deterministically from the evidence list. This is
     what runs in this submission's sample outputs since no API key is
     configured in the evaluation sandbox - it also means the agent is never
     blocked or degraded by an API outage in production.

Both modes produce the same structure: status, one-line headline, 3-6 bullet
reasons, and a "what needs attention" callout.
"""

from __future__ import annotations
import os


def _try_llm(project_result: dict) -> str | None:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return None
    try:
        import anthropic
    except ImportError:
        return None

    verdict = project_result["verdict"]
    evidence_lines = []
    for dim, s in project_result["signals"].items():
        if s["available"]:
            evidence_lines.append(f"[{dim}] score={s['score']}/100: " + " ".join(s["evidence"]))
        else:
            evidence_lines.append(f"[{dim}] no data available: " + " ".join(s["evidence"]))

    prompt = f"""You are writing a weekly project health note for a Professional Services VP.
Project: {project_result['project_name']}
RAG status (already determined by a rules engine - do not change it): {verdict['rag']}
Composite health score: {verdict.get('score')}

Evidence computed from the project plan (use ONLY these facts, do not invent numbers):
{chr(10).join('- ' + l for l in evidence_lines)}

Write:
1. One headline sentence stating the status and the single biggest driver.
2. 3-5 bullet points of plain-English reasoning grounded only in the evidence above.
3. One line: "Needs attention:" naming the most urgent follow-up, or "None - continue current cadence" if nothing stands out.
Keep it under 130 words total. No preamble, no markdown headers, just the content."""

    try:
        client = anthropic.Anthropic(api_key=api_key)
        resp = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=400,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(b.text for b in resp.content if b.type == "text").strip()
    except Exception:
        return None


def _template_narrative(project_result: dict) -> str:
    verdict = project_result["verdict"]
    rag = verdict["rag"]
    signals = project_result["signals"]

    # Rank available dimensions by how bad their score is, worst first
    ranked = sorted(
        ((k, v) for k, v in signals.items() if v["available"]),
        key=lambda kv: kv[1]["score"],
    )

    headline_map = {
        "Green": "on track",
        "Amber": "showing early warning signs and needs PM attention",
        "Red": "off track and needs leadership attention this week",
    }
    if ranked:
        worst_dim, worst = ranked[0]
        headline = (
            f"{project_result['project_name']} is {headline_map[rag]}, "
            f"driven primarily by {worst_dim} (score {worst['score']}/100)."
        )
    else:
        headline = f"{project_result['project_name']} status is {rag}; insufficient data for a detailed driver analysis."

    bullets = []
    for dim, s in ranked:
        if s["evidence"]:
            bullets.append(f"- ({dim.title()}, {s['score']}/100) {s['evidence'][0]}")
    for dim, s in signals.items():
        if not s["available"]:
            bullets.append(f"- ({dim.title()}, no data) {s['evidence'][0] if s['evidence'] else 'Not assessed - data unavailable.'}")

    attention_threshold = {"Green": 60, "Amber": 80, "Red": 100}[rag]
    needs_attention = "None - continue current cadence."
    if ranked and ranked[0][1]["score"] < attention_threshold:
        dim, s = ranked[0]
        needs_attention = s["evidence"][0] if s["evidence"] else f"Investigate {dim}."

    overrides = verdict.get("overrides_applied") or []
    override_note = (" Override rule applied: " + " ".join(overrides)) if overrides else ""

    return (
        headline + "\n\n" +
        "\n".join(bullets[:6]) +
        f"\n\nNeeds attention: {needs_attention}{override_note}"
    )


def generate_narrative(project_result: dict) -> dict:
    llm_text = _try_llm(project_result)
    if llm_text:
        return {"text": llm_text, "source": "claude-sonnet-4-6"}
    return {"text": _template_narrative(project_result), "source": "deterministic-template (no ANTHROPIC_API_KEY found)"}
