#!/bin/bash
# Stop-hook gate wrapper for caps. Reads the hook JSON on stdin. Cheaply
# short-circuits (no Python) when the project has no capabilities.yaml, so the
# vast majority of turns cost only a bash walk-up.
#
# WGP policy (stricter than upstream fail-open):
#   - Resolve a Python that can import yaml (venv → uv → python3).
#   - If no usable interpreter exists, BLOCK visibly instead of silently allowing.
#   - Always forward the gate's JSON decision; never swallow a failing state.
set -u
input=$(cat)

emit_block() {
  # Claude Code Stop hooks honor {"decision":"block","reason":"..."} on stdout.
  # Encode without requiring a working Python (the whole point of this path).
  local reason="$1"
  local escaped
  escaped=$(printf '%s' "$reason" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/'$'\t''/\\t/g' | awk '{printf "%s\\n", $0}' | sed 's/\\n$//')
  printf '%s\n' "{\"decision\":\"block\",\"reason\":\"${escaped}\"}"
}

# Resolve the project cwd from the payload; fall back to the process cwd.
cwd=$(printf '%s' "$input" | sed -n 's/.*"cwd"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n1)
[ -z "$cwd" ] && cwd="$PWD"

# Walk up looking for capabilities.yaml.
found=""
dir="$cwd"
while :; do
  if [ -f "$dir/capabilities.yaml" ]; then found="$dir"; break; fi
  parent=$(dirname "$dir")
  [ "$parent" = "$dir" ] && break
  dir="$parent"
done
[ -z "$found" ] && exit 0   # no manifest -> nothing to enforce

KIT="${CAPS_KIT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
ROOT="$found"

# Prefer an interpreter that can import yaml. Order:
#   1. CAPS_GATE_PYTHON (explicit override)
#   2. backend/venv (project convention)
#   3. .ctk/.venv (kit-local)
#   4. uv run --with pyyaml (ephemeral)
#   5. python3 on PATH
has_yaml() {
  local py="$1"
  [ -n "$py" ] || return 1
  if [ -x "$py" ] || command -v "$py" >/dev/null 2>&1; then
    "$py" -c "import yaml" >/dev/null 2>&1
  else
    return 1
  fi
}

PYTHON=""
CANDIDATES=()
[ -n "${CAPS_GATE_PYTHON:-}" ] && CANDIDATES+=("$CAPS_GATE_PYTHON")
CANDIDATES+=("$ROOT/backend/venv/bin/python")
CANDIDATES+=("$ROOT/backend/.venv/bin/python")
CANDIDATES+=("$KIT/.venv/bin/python")
CANDIDATES+=("python3")

for cand in "${CANDIDATES[@]}"; do
  if has_yaml "$cand"; then
    PYTHON="$cand"
    break
  fi
done

run_gate() {
  printf '%s' "$input" | PYTHONPATH="$KIT${PYTHONPATH:+:$PYTHONPATH}" "$@" -m caps gate
}

# Fail closed: empty/non-JSON stdout would otherwise let the Stop hook allow.
forward_or_block() {
  local out="$1" rc="$2" context="$3"
  if printf '%s' "$out" | grep -q '"decision"[[:space:]]*:[[:space:]]*"block"'; then
    printf '%s\n' "$out"
    return 0
  fi
  if [ "$rc" -eq 0 ] && [ -n "$out" ]; then
    printf '%s\n' "$out"
    return 0
  fi
  if [ "$rc" -eq 0 ] && [ -z "$out" ]; then
    # Allow decisions are empty stdout by design.
    return 0
  fi
  emit_block "caps Stop gate failed (${context}, exit ${rc}). Fix Python/PyYAML or the gate, then retry."
}

if [ -n "$PYTHON" ]; then
  gate_out=""
  set +e
  gate_out="$(run_gate "$PYTHON")"
  gate_rc=$?
  set -e
  forward_or_block "$gate_out" "$gate_rc" "python=$PYTHON"
  exit 0
fi

# uv can inject PyYAML without a persistent venv. Bound the call under the
# 30s hook timeout so a cold download still emits a visible block.
if command -v uv >/dev/null 2>&1; then
  uv_out_file="$(mktemp)"
  (
    printf '%s' "$input" | PYTHONPATH="$KIT${PYTHONPATH:+:$PYTHONPATH}" \
      uv run --with pyyaml --python python3 -m caps gate
  ) >"$uv_out_file" 2>/dev/null &
  uv_pid=$!
  uv_deadline=$((SECONDS + 20))
  uv_rc=0
  while kill -0 "$uv_pid" 2>/dev/null; do
    if [ "$SECONDS" -ge "$uv_deadline" ]; then
      kill "$uv_pid" 2>/dev/null || true
      wait "$uv_pid" 2>/dev/null || true
      rm -f "$uv_out_file"
      emit_block "caps Stop gate timed out waiting for uv to install/run PyYAML. Install PyYAML in backend/venv, then retry."
      exit 0
    fi
    sleep 0.2
  done
  wait "$uv_pid"
  uv_rc=$?
  uv_out="$(cat "$uv_out_file")"
  rm -f "$uv_out_file"
  forward_or_block "$uv_out" "$uv_rc" "uv"
  exit 0
fi

emit_block "caps Stop gate cannot run: no Python with PyYAML found (tried CAPS_GATE_PYTHON, backend/venv, .ctk/.venv, python3, uv). Install PyYAML or create backend/venv, then retry."
exit 0
