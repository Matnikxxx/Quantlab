"""Research explanations.

Deterministic text is always produced from the recorded numbers.  If ANTHROPIC_API_KEY is set and
the `anthropic` package is installed, Claude is additionally asked to (a) interpret the structured
results and (b) propose new experiments as JSON strategy specs.  Proposals are validated by
`validate_spec` and backtested like any other candidate; the LLM never executes code and never sees
raw candles - only aggregated statistics.  Cost is bounded by MAX_TOKENS per call (2 calls per cycle).
"""
from __future__ import annotations

import json
import os

MODEL = os.environ.get("QUANTLAB_LLM_MODEL", "claude-opus-5-5")
MAX_TOKENS = 16000


def deterministic_summary(run: dict) -> str:
    lines = [f"Research run {run['run_key']} (config v{run.get('config_version')}).",
             f"Candles processed: {run.get('candles_processed', 0):,} 1-minute rows across {', '.join(run.get('instruments', []))}.",
             f"Data window: {run.get('data_window')}; in-sample/out-of-sample split at {run.get('split')}."]
    for cat, c in run.get("categories", {}).items():
        lines.append(f"- {cat}: {c['generated']} generated, {c['skipped_known']} skipped (already tested), {c['screened']} screened, "
                     f"{c['validated_count']} passed validation, {c['rejected_count']} rejected.")
    v = run.get("validated", [])
    if v:
        lines.append("Strategies passing every validation gate (awaiting YOUR approval before paper trading):")
        for s in v:
            o = s["out_of_sample"]
            lines.append(f"  * {s['id']}: OOS {o['total_trades']} trades, win rate {o['win_rate']}, expectancy {o['expectancy_r']}R, PF {o['profit_factor']}")
    else:
        lines.append("No strategy passed all validation gates in this cycle. This is a valid research outcome; "
                     "nothing is promoted.")
    ev = [e for e in run.get("ict_event_study", []) if e.get("supports_hypothesis")]
    lines.append(f"ICT concepts with statistically supported directional follow-through (|t|>2 vs baseline): "
                 f"{', '.join(e['concept'] for e in ev) or 'none'}.")
    return "\n".join(lines)


def _client():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    try:
        import anthropic
    except ImportError:
        return None
    return anthropic.Anthropic()


PROPOSAL_SCHEMA = {
    "type": "object",
    "properties": {
        "interpretation": {"type": "string"},
        "next_experiments": {"type": "array", "items": {"type": "string"}},
        "proposals": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string"}, "direction": {"type": "string", "enum": ["long", "short"]},
                "category": {"type": "string", "enum": ["ict", "independent", "hybrid"]},
                "hypothesis": {"type": "string"},
                "conditions": {"type": "array", "items": {"type": "object", "properties": {
                    "f": {"type": "string"}, "op": {"type": "string", "enum": ["==", "!=", ">", ">=", "<", "<="]},
                    "v": {"type": "number"}}, "required": ["f", "op", "v"], "additionalProperties": False}},
                "stop_atr": {"type": "number"}, "target_r": {"type": "number"}},
            "required": ["name", "direction", "category", "hypothesis", "conditions", "stop_atr", "target_r"],
            "additionalProperties": False}}},
    "required": ["interpretation", "next_experiments", "proposals"],
    "additionalProperties": False,
}


def llm_review(summary: dict, features: list[str]) -> dict | None:
    """Returns {'interpretation', 'next_experiments', 'proposals', 'model', 'usage'} or None if unavailable."""
    client = _client()
    if client is None:
        return None
    prompt = (
        "You are a quantitative research analyst reviewing a systematic research cycle on index CFDs "
        "(NAS100, US30, US500). The JSON below holds ONLY aggregated, recorded statistics. Interpret what is and is "
        "not supported by evidence (be sceptical about multiple testing and small samples), list the next experiments, "
        "and propose up to 6 new strategy hypotheses using ONLY features from the provided list. Forward-looking "
        "columns do not exist. Do not claim profitability.\n\nFEATURES:\n" + ", ".join(sorted(features)) +
        "\n\nRESULTS:\n" + json.dumps(summary, default=str)[:150000])
    resp = client.beta.messages.create(
        model=MODEL, max_tokens=MAX_TOKENS,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": PROPOSAL_SCHEMA}},
        messages=[{"role": "user", "content": prompt}])
    if resp.stop_reason == "refusal":
        return {"error": "model declined", "model": resp.model}
    text = next((b.text for b in resp.content if b.type == "text"), "{}")
    out = json.loads(text)
    out["model"] = resp.model
    out["usage"] = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
    return out


def proposals_to_specs(proposals: list[dict], cfg: dict, run_key: str) -> list[dict]:
    """Convert LLM proposals into validated specs; invalid ones are dropped with reasons."""
    from ..strategy.spec import SpecError, validate_spec
    specs, rejected = [], []
    for k, p in enumerate(proposals or []):
        spec = {"id": f"llm-{run_key[-8:].lower()}-{k:02d}-{p['direction']}", "name": f"AI proposal: {p['name']}"[:120],
                "category": p["category"], "version": 1, "direction": p["direction"], "instruments": cfg["instruments"],
                "execution_tf": cfg["research"]["execution_timeframe"], "sessions": cfg["sessions"],
                "timeframes": [cfg["research"]["execution_timeframe"]],
                "entry": {"type": "market", "conditions": p["conditions"]},
                "stop": {"type": "atr", "mult": max(0.3, min(5.0, float(p["stop_atr"])))},
                "targets": [{"r": max(0.5, min(6.0, float(p["target_r"]))), "frac": 1.0}],
                "max_hold_bars": 48, "hypothesis": p["hypothesis"], "evidence": "LLM proposal from aggregated statistics",
                "weaknesses": "Model-generated hypothesis; must survive the same validation as all candidates.",
                "explanation": p["hypothesis"]}
        try:
            specs.append(validate_spec(spec))
        except SpecError as ex:
            rejected.append({"proposal": p, "errors": ex.errors})
    return specs, rejected
