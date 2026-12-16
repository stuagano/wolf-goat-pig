import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '../api/client';
import { formatDay } from '../utils/dates';
import { formatQuarters } from '../utils/quarters';
import { headToHeadPath } from '../components/profile/RivalsSection';
import '../styles/clubhouse-theme.css';
import './PlayerProfilePage.css';

const recordText = (record, games) =>
  `${record.wins}-${record.losses}${record.ties ? `-${record.ties}` : ''} in ${games} games`;

function PlayerSelect({ label, value, players, onChange }) {
  return (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 13, color: '#6b7280' }}>
      {label}
      <select
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        style={{ padding: '8px 10px', borderRadius: 8, border: '1px solid #d1d5db', minWidth: 180 }}
      >
        {players.includes(value) ? null : <option value={value}>{value}</option>}
        {players.map((player) => (
          <option key={player} value={player}>
            {player}
          </option>
        ))}
      </select>
    </label>
  );
}

/**
 * Head-to-head comparison between two players across every season, keyed by
 * leaderboard names so archive-only players work too.
 */
const HeadToHeadPage = () => {
  const { playerA, playerB } = useParams();
  const navigate = useNavigate();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [roster, setRoster] = useState([]);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError(null);
    api.GET('/data/rivalries/{player}/head-to-head/{opponent}', {
      params: { path: { player: playerA, opponent: playerB } },
    })
      .then(({ data: body, error: err }) => {
        if (cancelled) return;
        if (err) setError('No head-to-head record for that pairing.');
        else setData(body);
      })
      .catch(() => {
        if (!cancelled) setError('No head-to-head record for that pairing.');
      });
    return () => {
      cancelled = true;
    };
  }, [playerA, playerB]);

  useEffect(() => {
    let cancelled = false;
    api.GET('/data/leaderboard/all-time', { params: { query: { min_games: 0 } } })
      .then(({ data: body }) => {
        if (cancelled || !body?.players) return;
        setRoster(body.players.map((entry) => entry.member));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const players = useMemo(() => {
    const names = new Set(roster);
    if (playerA) names.add(playerA);
    if (playerB) names.add(playerB);
    return [...names].sort((a, b) => a.localeCompare(b));
  }, [roster, playerA, playerB]);

  const pick = (a, b) => navigate(headToHeadPath(a, b));

  return (
    <div className="wgp-clubhouse wgp-profile">
      <div className="wgp-clubhouse__inner wgp-profile__inner">
        <div className="wgp-clubhouse__section">
          <span className="wgp-clubhouse__section-title">Head to head</span>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'flex-end', marginBottom: 16 }}>
            <PlayerSelect label="Player" value={playerA} players={players} onChange={(a) => pick(a, playerB)} />
            <PlayerSelect label="Opponent" value={playerB} players={players} onChange={(b) => pick(playerA, b)} />
          </div>

          {error && (
            <div style={{ textAlign: 'center', padding: '40px 0' }}>
              <div style={{ fontSize: 32, marginBottom: 8 }}>🏌️</div>
              <p style={{ color: '#9a3412' }}>{error}</p>
            </div>
          )}

          {!error && !data && <p className="wgp-profile__empty">Loading head to head…</p>}

          {!error && data && data.games_together === 0 && (
            <p className="wgp-profile__empty">
              {data.player_a.member} and {data.player_b.member} have not shared a game yet.
            </p>
          )}

          {!error && data && data.games_together > 0 && (
            <>
              <div className="wgp-profile__scoreboard">
                <p className="wgp-profile__season">
                  {data.player_a.member} vs {data.player_b.member}
                </p>
                <div className="wgp-profile__stat">
                  <div className="wgp-profile__stat-value">{recordText(data.record, data.games_together)}</div>
                  <div className="wgp-profile__stat-label">Record</div>
                </div>
                <div className="wgp-profile__stat">
                  <div className="wgp-profile__stat-value">{formatQuarters(data.net_quarters)}</div>
                  <div className="wgp-profile__stat-label">Net quarters</div>
                </div>
              </div>

              {data.seasons.length > 0 && (
                <div className="wgp-season-card-wrap">
                  <table className="wgp-season-card">
                    <thead>
                      <tr>
                        <th>Season</th>
                        <th>W</th>
                        <th>L</th>
                        <th>T</th>
                        <th>Games</th>
                        <th>Net</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.seasons.map((season) => (
                        <tr key={season.season}>
                          <td>{season.season}</td>
                          <td>{season.wins}</td>
                          <td>{season.losses}</td>
                          <td>{season.ties}</td>
                          <td>{season.games}</td>
                          <td>{formatQuarters(season.net_quarters)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {data.recent_games.length > 0 && (
                <>
                  <span className="wgp-clubhouse__section-title">Recent games</span>
                  <div className="wgp-profile__ledger">
                    {data.recent_games.map((game, index) => (
                      <div key={`${game.date}-${index}`} className="wgp-profile__ledger-item">
                        <div className="wgp-profile__ledger-row">
                          <div className="wgp-profile__ledger-primary">
                            {formatDay(game.date) || '—'}
                            <span className="wgp-profile__ledger-secondary">{game.season}</span>
                          </div>
                          <span className="wgp-profile__ledger-secondary">
                            {formatQuarters(game.player_a_score)} – {formatQuarters(game.player_b_score)}
                            {game.winner === 'tie'
                              ? ' · tie'
                              : ` · ${game.winner === 'a' ? data.player_a.member : data.player_b.member}`}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </>
          )}
        </div>
        {data?.player_a?.player_id && (
          <p className="wgp-profile__badges-hint">
            <Link to={`/players/${data.player_a.player_id}`}>Back to {data.player_a.member}&rsquo;s profile</Link>
          </p>
        )}
      </div>
    </div>
  );
};

export default HeadToHeadPage;
