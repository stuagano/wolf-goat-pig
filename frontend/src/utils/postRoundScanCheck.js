/**
 * Best-effort comparison of typed post-a-round totals vs a scorecard scan.
 * Never mutates typed values — only builds a gentle warning summary.
 */

const normalizeName = (name) => String(name || "").trim().toLowerCase();

/** Final running total per scanned player (hole 18, or the highest hole present). */
export function finalTotalsFromScan(scan) {
  const players = scan?.players || [];
  const totals = scan?.running_totals || [];
  const byPlayer = new Map();
  for (const entry of totals) {
    const pi = entry.player_index;
    const hole = Number(entry.hole) || 0;
    const prev = byPlayer.get(pi);
    if (!prev || hole >= prev.hole) {
      byPlayer.set(pi, { hole, value: Number(entry.value) });
    }
  }
  return players.map((player, index) => ({
    name: player?.name || `Player ${index + 1}`,
    value: byPlayer.has(index) ? byPlayer.get(index).value : null,
  }));
}

/**
 * @param {Record<string, number|string>} typedScores - name → typed quarters
 * @param {object} scan - /scorecard/scan response
 * @returns {{ mismatches: Array, flags: Array, scannedTotals: Array, lines: string[] }}
 */
export function buildScanWarning(typedScores, scan) {
  const scannedTotals = finalTotalsFromScan(scan);
  const flags = scan?.validation?.flags || [];
  const typedByName = new Map(
    Object.entries(typedScores || {}).map(([name, score]) => [normalizeName(name), Number(score)]),
  );

  const mismatches = [];
  let matched = 0;
  for (const scanned of scannedTotals) {
    const key = normalizeName(scanned.name);
    if (!typedByName.has(key) || scanned.value == null || Number.isNaN(scanned.value)) {
      continue;
    }
    matched += 1;
    const typed = typedByName.get(key);
    if (typed !== scanned.value) {
      mismatches.push({
        name: scanned.name,
        typed,
        scanned: scanned.value,
      });
    }
  }

  const lines = [];
  if (mismatches.length) {
    lines.push(
      ...mismatches.map(
        (m) => `${m.name}: typed ${m.typed >= 0 ? "+" : ""}${m.typed}, photo ${m.scanned >= 0 ? "+" : ""}${m.scanned}`,
      ),
    );
  } else if (matched === 0 && scannedTotals.some((s) => s.value != null)) {
    lines.push(
      "Couldn’t match player names reliably — compare typed totals with the photo read:",
      ...scannedTotals
        .filter((s) => s.value != null)
        .map((s) => `${s.name}: photo ${s.value >= 0 ? "+" : ""}${s.value}`),
    );
  }

  for (const flag of flags) {
    const msg = flag.message || flag.kind || `Hole ${flag.hole} looks off`;
    if (!lines.includes(msg)) lines.push(msg);
  }

  if (!lines.length && scan?.validation && scan.validation.valid === false) {
    const bad = Object.keys(scan.validation.bad_holes || {});
    if (bad.length) {
      lines.push(`Photo scan flagged hole(s) ${bad.join(", ")} that don’t sum to zero.`);
    }
  }

  return { mismatches, flags, scannedTotals, lines };
}
