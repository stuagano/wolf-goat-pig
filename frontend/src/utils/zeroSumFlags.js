/**
 * Diagnose zero-sum imbalances on scorecard running totals.
 * Mirrors backend/app/services/zero_sum_flags.py — never mutates totals.
 */

const TOL = 0.5;

export function signedCellValue(entry) {
  if (entry == null) return null;
  const raw = entry.value;
  if (raw === undefined || raw === null || raw === '') return null;
  const value = Number(raw);
  if (!Number.isFinite(value)) return null;
  if (entry.is_circled) return -Math.abs(value);
  return value;
}

function asNumber(value) {
  const rounded = Math.round(value);
  if (Math.abs(value - rounded) < 1e-9) return rounded;
  return value;
}

function formatPlain(value) {
  const n = asNumber(value);
  if (n < 0) return `circled ${Math.abs(n)}`;
  if (n > 0) return `+${n}`;
  return '0';
}

function formatRaw(value) {
  return String(asNumber(value));
}

function playerName(players, index) {
  const name = players?.[index]?.name;
  return name || `Player ${index + 1}`;
}

/**
 * @param {Array<{name?: string}>} players
 * @param {Array<{player_index: number, hole: number, value: number, is_circled?: boolean}>} runningTotals
 * @param {{ minHole?: number, maxHole?: number }} [opts]
 * @returns {Array<object>}
 */
export function buildZeroSumFlags(players, runningTotals, opts = {}) {
  const minHole = opts.minHole ?? 1;
  const maxHole = opts.maxHole ?? 18;
  const n = players?.length ?? 0;
  if (!n) return [];

  const cells = new Map();
  for (const entry of runningTotals || []) {
    const pi = Number(entry.player_index);
    const hole = Number(entry.hole);
    if (!Number.isFinite(pi) || !Number.isFinite(hole)) continue;
    cells.set(`${pi}-${hole}`, entry);
  }

  let prev = Array(n).fill(0);
  const flags = [];

  for (let hole = minHole; hole <= maxHole; hole += 1) {
    const present = [];
    for (let pi = 0; pi < n; pi += 1) {
      present.push(signedCellValue(cells.get(`${pi}-${hole}`)));
    }

    if (present.every((v) => v == null)) {
      continue;
    }

    const resolved = [];
    const deltas = [];
    for (let pi = 0; pi < n; pi += 1) {
      const val = present[pi] != null ? present[pi] : prev[pi];
      resolved.push(val);
      deltas.push(val - prev[pi]);
    }

    const offBy = deltas.reduce((a, b) => a + b, 0);
    if (Math.abs(offBy) <= TOL) {
      prev = resolved;
      continue;
    }

    const missing = present.map((v, pi) => (v == null ? pi : null)).filter((pi) => pi != null);
    const candidates = [];

    for (let pi = 0; pi < n; pi += 1) {
      if (present[pi] == null) continue;
      const flipped = -present[pi];
      const newDelta = flipped - prev[pi];
      const newOff = offBy - deltas[pi] + newDelta;
      if (Math.abs(newOff) > TOL) continue;
      const name = playerName(players, pi);
      const missedCircle = present[pi] > 0;
      const kindWord = missedCircle ? 'missed circle' : 'extra circle';
      candidates.push({
        hole,
        off_by: asNumber(offBy),
        kind: 'sign_flip',
        player_index: pi,
        player_name: name,
        suggested_value: asNumber(flipped),
        suggested_is_circled: flipped < 0,
        priority: 0,
        message:
          `Hole ${hole} is off by ${formatPlain(offBy)}. ` +
          `Probable ${kindWord} on ${name}: ` +
          `${formatRaw(present[pi])} may should be ${formatPlain(flipped)}.`,
      });
    }

    if (missing.length === 1) {
      const pi = missing[0];
      const suggested = prev[pi] - offBy;
      const name = playerName(players, pi);
      candidates.push({
        hole,
        off_by: asNumber(offBy),
        kind: 'blank_cell',
        player_index: pi,
        player_name: name,
        suggested_value: asNumber(suggested),
        suggested_is_circled: suggested < 0,
        priority: 1,
        message:
          `Hole ${hole}: ${name} is blank while other players changed. ` +
          `Suggested value ${formatPlain(suggested)} to balance.`,
      });
    } else if (missing.length > 1) {
      const names = missing.map((pi) => playerName(players, pi)).join(', ');
      candidates.push({
        hole,
        off_by: asNumber(offBy),
        kind: 'blank_cell',
        player_index: missing[0],
        player_name: playerName(players, missing[0]),
        suggested_value: null,
        suggested_is_circled: null,
        priority: 1,
        message: `Hole ${hole} is off by ${formatPlain(offBy)}. Blank for: ${names}.`,
      });
    }

    if (missing.length === 0) {
      const changers = [];
      for (let pi = 0; pi < n; pi += 1) {
        if (Math.abs(deltas[pi]) > TOL) changers.push(pi);
      }
      const targets = changers.length ? changers : [...Array(n).keys()];
      for (const pi of targets) {
        if (present[pi] == null) continue;
        const suggested = present[pi] - offBy;
        const name = playerName(players, pi);
        candidates.push({
          hole,
          off_by: asNumber(offBy),
          kind: 'single_player',
          player_index: pi,
          player_name: name,
          suggested_value: asNumber(suggested),
          suggested_is_circled: suggested < 0,
          priority: changers.includes(pi) ? 2 : 3,
          message:
            `Hole ${hole} is off by ${formatPlain(offBy)}. ` +
            `${name} went from ${formatRaw(prev[pi])} to ${formatRaw(present[pi])}; ` +
            `check it, it may should be ${formatRaw(suggested)}.`,
        });
      }
    }

    if (!candidates.length) {
      const changedNames = [];
      for (let pi = 0; pi < n; pi += 1) {
        if (Math.abs(deltas[pi]) > TOL && present[pi] != null) {
          changedNames.push(playerName(players, pi));
        }
      }
      const who = changedNames.length ? changedNames.join(', ') : 'no single player';
      candidates.push({
        hole,
        off_by: asNumber(offBy),
        kind: 'unexplained',
        player_index: null,
        player_name: null,
        suggested_value: null,
        suggested_is_circled: null,
        priority: 9,
        message: `Hole ${hole} is off by ${formatPlain(offBy)}. Players who changed: ${who}.`,
      });
    }

    candidates.sort((a, b) => a.priority - b.priority || Math.abs(a.off_by) - Math.abs(b.off_by));
    for (const c of candidates) {
      const { priority: _p, ...flag } = c;
      flags.push(flag);
    }

    prev = resolved;
  }

  return flags;
}

/**
 * Build running_totals entries from the review grid map `{ "pi-hole": value }`.
 */
export function runningTotalsFromValues(values, playerCount) {
  const totals = [];
  for (let pi = 0; pi < playerCount; pi += 1) {
    for (let hole = 1; hole <= 18; hole += 1) {
      const raw = values[`${pi}-${hole}`];
      if (raw === '' || raw == null) continue;
      const value = Number(raw);
      if (!Number.isFinite(value)) continue;
      totals.push({
        player_index: pi,
        hole,
        value,
        is_circled: value < 0,
      });
    }
  }
  return totals;
}
