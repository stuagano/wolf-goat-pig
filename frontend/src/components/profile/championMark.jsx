import React from 'react';

/** "2025-2026" -> "2025-26". Other labels, including Career, stay as written. */
export function shortSeason(season) {
  const match = /^(\d{4})-(\d{4})$/.exec(season || '');
  if (!match) return season;
  return `${match[1]}-${match[2].slice(2)}`;
}

export function championTitle(seasons) {
  return (seasons || []).map((season) => `${shortSeason(season)} Champion`).join(', ');
}

export function ChampionMark({ seasons }) {
  if (!seasons || seasons.length === 0) return null;
  const title = championTitle(seasons);
  return (
    <span className="wgp-champion-badge" role="img" title={title} aria-label={title}>
      <span aria-hidden="true">🏆</span>
      {seasons.length > 1 && <span className="wgp-champion-badge__count">{seasons.length}</span>}
    </span>
  );
}
