#!/usr/bin/env bash
# Runs one engine command inside GitHub Actions. Workflow inputs arrive ONLY as IN_* environment
# variables (never interpolated into shell code) and are passed as separate argv entries.
# The Worker already validated them; the engine validates them again.
set -euo pipefail
cmd="$1"; args=()
for name in request_id instruments timeframes sessions research_type risk_pct capital history_start force_fresh execution_tf \
            start end max_days strategies strategy instrument date session display_tf kind sizing; do
  var="IN_${name^^}"; val="${!var:-}"
  [ -n "$val" ] || continue
  if [ "$name" = sessions ] && [ "$val" = both ]; then val=london,newyork; fi
  args+=("--${name//_/-}" "$val")
done
if [[ ( "$cmd" = research || "$cmd" = monthly ) && -z "${ANTHROPIC_API_KEY:-}" ]]; then args+=("--no-llm"); fi
cd "$(dirname "$0")/../engine"
exec python -m quantlab "$cmd" "${args[@]}"
