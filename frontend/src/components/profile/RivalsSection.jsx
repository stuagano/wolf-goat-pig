import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../api/client';
import { formatQuarters } from '../../utils/quarters';

export const headToHeadPath = (player, opponent) =>
  `/head-to-head/${encodeURIComponent(player)}/${encodeURIComponent(opponent)}`;

const recordText = (rival) => {
  const { wins, losses, ties } = rival.record;
  return `${wins}-${losses}${ties ? `-${ties}` : ''} in ${rival.games_together} games`;
};

/**
 * Top rivals by games together across every season. Each row opens the
 * head-to-head view against this profile's player.
 */
export default function RivalsSection({ name }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!name) return undefined;
    let cancelled = false;
    setData(null);
    setError(null);
    api.GET('/data/rivalries/{player}', { params: { path: { player: name } } })
      .then(({ data: body, error: err }) => {
        if (cancelled) return;
        if (err) setError('Could not load rivals.');
        else setData(body);
      })
      .catch(() => {
        if (!cancelled) setError('Could not load rivals.');
      });
    return () => {
      cancelled = true;
    };
  }, [name]);

  if (!name) return null;
  const rivals = Array.isArray(data?.rivals) ? data.rivals : [];
  return (
    <div className="wgp-clubhouse__section">
      <span className="wgp-clubhouse__section-title">Rivals</span>
      {error && <p className="wgp-profile__empty">{error}</p>}
      {!error && !data && <p className="wgp-profile__empty">Loading rivals…</p>}
      {!error && data && rivals.length === 0 && (
        <p className="wgp-profile__empty">No rivalries yet — play more games together.</p>
      )}
      {!error && rivals.length > 0 && (
        <div className="wgp-profile__ledger">
          {rivals.map((rival) => (
            <div key={rival.member} className="wgp-profile__ledger-item">
              <div className="wgp-profile__ledger-row">
                <div className="wgp-profile__ledger-primary">
                  <Link to={headToHeadPath(name, rival.member)} className="hover:underline">
                    {rival.member}
                  </Link>
                  <span className="wgp-profile__ledger-secondary">{recordText(rival)}</span>
                </div>
                <span
                  className={`wgp-profile__score ${
                    rival.net_quarters >= 0 ? 'wgp-profile__score--win' : 'wgp-profile__score--loss'
                  }`}
                >
                  {formatQuarters(rival.net_quarters)}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
