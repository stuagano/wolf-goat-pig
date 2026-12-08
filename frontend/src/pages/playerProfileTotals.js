// history_summary is the current season. game_history may be only the recent slice.
export const profileTotals = (profile) => {
  const history = profile?.game_history ?? [];
  const summary = profile?.history_summary;
  const scored = history.filter(g => g.score != null && g.score_eligible !== false);
  const knownAppearances = summary?.known_appearances ?? history.length;
  const scoredCount = summary?.scored_rounds ?? scored.length;
  const totalQuarters = summary
    ? summary.total_quarters
    : (scored.length ? scored.reduce((sum, g) => sum + g.score, 0) : null);
  const avgQuarters = summary
    ? summary.avg_quarters
    : (scored.length ? totalQuarters / scored.length : null);
  const roundsWithDetail = summary?.rounds_with_hole_detail
    ?? history.filter(g => Array.isArray(g.holes) && g.holes.length > 0).length;
  return {
    knownAppearances,
    scoredCount,
    incompleteCount: summary?.incomplete_rounds ?? knownAppearances - scoredCount,
    totalQuarters,
    avgQuarters,
    roundsWithDetail,
  };
};
