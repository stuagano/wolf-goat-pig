import React, { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api/client';
import RivalsSection from '../components/profile/RivalsSection';
import { shortSeason } from '../components/profile/championMark';
import { formatDay } from '../utils/dates';
import { formatAverageQuarters } from '../utils/formatAverageQuarters';
import { formatQuarters } from '../utils/quarters';
import '../styles/clubhouse-theme.css';
import './PlayerProfilePage.css';

export const careerPath = (name) => `/career/${encodeURIComponent(name)}`;

const WIN = '#15803d';
const LOSS = '#b91c1c';

/**
 * Net quarters per season as diverging bars. Plain SVG: no chart dependency.
 */
function SeasonTrendChart({ seasons }) {
  const width = 720;
  const height = 220;
  const padX = 12;
  const plotTop = 26;
  const plotBottom = height - 30;
  const up = Math.max(0, ...seasons.map((s) => s.quarters));
  const down = Math.max(0, ...seasons.map((s) => -s.quarters));
  const span = up + down || 1;
  const scale = (value) => ((plotBottom - plotTop) * Math.abs(value)) / span;
  const zeroY = plotTop + scale(up);
  const slot = (width - padX * 2) / seasons.length;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label="Net quarters per season"
      style={{ width: '100%', height: 'auto', display: 'block' }}
    >
      <line x1={padX} x2={width - padX} y1={zeroY} y2={zeroY} stroke="#9ca3af" strokeWidth={1} />
      {seasons.map((season, i) => {
        const barWidth = slot * 0.7;
        const x = padX + i * slot + (slot - barWidth) / 2;
        const barHeight = Math.max(scale(season.quarters), 1);
        const y = season.quarters >= 0 ? zeroY - barHeight : zeroY;
        const labelY = season.quarters >= 0 ? y - 4 : y + barHeight + 12;
        return (
          <g key={season.season}>
            <rect x={x} y={y} width={barWidth} height={barHeight} rx={3} fill={season.quarters >= 0 ? WIN : LOSS} />
            <text x={x + barWidth / 2} y={labelY} textAnchor="middle" fontSize={11} fill="#374151">
              {formatQuarters(season.quarters)}
            </text>
            <text x={x + barWidth / 2} y={height - 8} textAnchor="middle" fontSize={11} fill="#6b7280">
              {shortSeason(season.season)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

const finishText = (row) => `${row.tied ? 'T' : ''}${row.rank} of ${row.field_size}`;

const streakText = (streaks) => {
  if (!streaks?.current_type) return '—';
  return `${streaks.current_type === 'win' ? 'W' : 'L'}${streaks.current_length}`;
};

const gameText = (game) => [formatDay(game.date) || null, game.season].filter(Boolean).join(' · ');

/**
 * One player's career across every season, keyed by leaderboard name so
 * archive-only players work too.
 */
const CareerPage = () => {
  const { name } = useParams();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!name) return undefined;
    let cancelled = false;
    setData(null);
    setError(null);
    api.GET('/data/careers/{player}', { params: { path: { player: name } } })
      .then(({ data: body, error: err }) => {
        if (cancelled) return;
        if (err) setError('No career record for that player.');
        else setData(body);
      })
      .catch(() => {
        if (!cancelled) setError('No career record for that player.');
      });
    return () => {
      cancelled = true;
    };
  }, [name]);

  const seasons = Array.isArray(data?.seasons) ? data.seasons : [];
  const titles = Array.isArray(data?.titles) ? data.titles : [];

  return (
    <div className="wgp-clubhouse wgp-profile">
      <div className="wgp-clubhouse__inner wgp-profile__inner">
        <div className="wgp-clubhouse__section">
          <span className="wgp-clubhouse__section-title">Career</span>
          <h1 className="wgp-profile__name">{data?.member || name}</h1>
          {error && <p className="wgp-profile__empty">{error}</p>}
          {!error && !data && <p className="wgp-profile__empty">Loading career…</p>}
          {!error && data && seasons.length === 0 && (
            <p className="wgp-profile__empty">No scored games yet.</p>
          )}
          {!error && data && seasons.length > 0 && (
            <>
              <div className="wgp-profile__scoreboard">
                <p className="wgp-profile__season">Every season on record</p>
                {[
                  { label: 'Total quarters', value: formatQuarters(data.total_quarters) },
                  { label: 'Games', value: data.games_played },
                  { label: 'Avg per game', value: formatAverageQuarters(data.average_per_game) ?? '—' },
                  { label: 'Seasons', value: data.seasons_played },
                  { label: 'Titles', value: titles.length ? `${titles.length} 🏆` : '—' },
                  {
                    label: 'Best season',
                    value: data.best_season
                      ? `${shortSeason(data.best_season.season)} (${formatQuarters(data.best_season.quarters)})`
                      : '—',
                  },
                ].map(({ label, value }) => (
                  <div key={label} className="wgp-profile__stat">
                    <div className="wgp-profile__stat-value">{value}</div>
                    <div className="wgp-profile__stat-label">{label}</div>
                  </div>
                ))}
              </div>

              <div className="wgp-clubhouse__section">
                <span className="wgp-clubhouse__section-title">Season trend</span>
                <SeasonTrendChart seasons={seasons} />
              </div>

              <div className="wgp-profile__scoreboard">
                <p className="wgp-profile__season">Streaks</p>
                {[
                  { label: 'Longest win streak', value: data.streaks.longest_win },
                  { label: 'Longest losing streak', value: data.streaks.longest_losing },
                  { label: 'Current streak', value: streakText(data.streaks) },
                ].map(({ label, value }) => (
                  <div key={label} className="wgp-profile__stat">
                    <div className="wgp-profile__stat-value">{value}</div>
                    <div className="wgp-profile__stat-label">{label}</div>
                  </div>
                ))}
              </div>

              {(data.best_game || data.worst_game) && (
                <div className="wgp-profile__ledger">
                  {data.best_game && (
                    <div className="wgp-profile__ledger-item">
                      <div className="wgp-profile__ledger-row">
                        <div className="wgp-profile__ledger-primary">
                          Best game
                          <span className="wgp-profile__ledger-secondary">{gameText(data.best_game)}</span>
                        </div>
                        <span className="wgp-profile__score wgp-profile__score--win">
                          {formatQuarters(data.best_game.quarters)}
                        </span>
                      </div>
                    </div>
                  )}
                  {data.worst_game && (
                    <div className="wgp-profile__ledger-item">
                      <div className="wgp-profile__ledger-row">
                        <div className="wgp-profile__ledger-primary">
                          Worst game
                          <span className="wgp-profile__ledger-secondary">{gameText(data.worst_game)}</span>
                        </div>
                        <span className="wgp-profile__score wgp-profile__score--loss">
                          {formatQuarters(data.worst_game.quarters)}
                        </span>
                      </div>
                    </div>
                  )}
                </div>
              )}

              <div className="wgp-season-card-wrap">
                <table className="wgp-season-card">
                  <thead>
                    <tr>
                      <th>Season</th>
                      <th>Games</th>
                      <th>Quarters</th>
                      <th>Avg</th>
                      <th>Finish</th>
                      <th>Cumulative</th>
                    </tr>
                  </thead>
                  <tbody>
                    {seasons.map((row) => (
                      <tr key={row.season}>
                        <td>
                          {shortSeason(row.season)}
                          {row.title ? ' 🏆' : ''}
                          {row.season === data.current_season ? ' · current' : ''}
                        </td>
                        <td>{row.games}</td>
                        <td className={row.quarters >= 0 ? 'wgp-profile__score--win' : 'wgp-profile__score--loss'}>
                          {formatQuarters(row.quarters)}
                        </td>
                        <td>{formatAverageQuarters(row.average) ?? '—'}</td>
                        <td>{finishText(row)}</td>
                        <td className={row.cumulative_quarters >= 0 ? 'wgp-profile__score--win' : 'wgp-profile__score--loss'}>
                          {formatQuarters(row.cumulative_quarters)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
          {data?.player_id && (
            <p className="wgp-profile__badges-hint">
              <Link to={`/players/${data.player_id}`}>Back to {data.member}&rsquo;s profile</Link>
            </p>
          )}
        </div>

        {!error && data && <RivalsSection name={data.member} />}
      </div>
    </div>
  );
};

export default CareerPage;
