import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChampionMark } from '../components/profile/championMark';
import { apiConfig } from '../config/api.config';
import '../styles/clubhouse-theme.css';
import './PlayersRosterPage.css';

const API_URL = apiConfig.baseUrl;

async function loadTitles() {
  try {
    const res = await fetch(`${API_URL}/players/season-champions`);
    if (!res.ok) return new Map();
    const rows = await res.json();
    if (!Array.isArray(rows)) return new Map();
    const titles = new Map();
    for (const row of rows) {
      if (!row || row.player_id == null || !Array.isArray(row.seasons)) continue;
      const merged = titles.get(row.player_id) || [];
      for (const season of row.seasons) {
        if (!merged.includes(season)) merged.push(season);
      }
      if (merged.length > 0) titles.set(row.player_id, merged);
    }
    return titles;
  } catch {
    return new Map();
  }
}

// A handicap_source of "default" is the 18.0 placeholder (unknown / pending a
// GHIN sync), so we show it as pending rather than a real handicap value.
const isPendingHandicap = (source) => !source || source === 'default';

const PlayersRosterPage = () => {
  const navigate = useNavigate();
  const [players, setPlayers] = useState([]);
  const [titles, setTitles] = useState(new Map());
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      try {
        const res = await fetch(`${API_URL}/players/all`);
        if (!res.ok) throw new Error('Failed to load players');
        const data = await res.json();
        if (cancelled) return;
        const humans = data
          .filter(p => !p.is_ai)
          .sort((a, b) => a.name.localeCompare(b.name));
        setPlayers(humans);
        setError(null);
        setLoading(false);
        const loaded = await loadTitles();
        if (!cancelled) setTitles(loaded);
      } catch (e) {
        if (!cancelled) {
          setError(e.message);
          setLoading(false);
        }
      }
    };
    load();
    return () => { cancelled = true; };
  }, []);

  if (loading) {
    return (
      <div className="wgp-clubhouse wgp-roster">
        <div style={{ display: 'flex', justifyContent: 'center', padding: 80, color: '#6b7280' }}>
          Loading...
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="wgp-clubhouse wgp-roster">
        <div style={{ maxWidth: 600, margin: '0 auto', padding: '60px 20px', textAlign: 'center' }}>
          <p style={{ color: '#9a3412' }}>{error}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="wgp-clubhouse wgp-roster">
      <div className="wgp-clubhouse__inner wgp-roster__inner">
        <h1 className="wgp-roster__heading">Players</h1>
        <p className="wgp-roster__subheading">
          {players.length} player{players.length === 1 ? '' : 's'}
        </p>

        <div className="wgp-roster__grid">
          {players.map(p => (
            <button
              key={p.id}
              onClick={() => navigate(`/players/${p.id}`)}
              className="wgp-clubhouse__section wgp-roster__card"
            >
              <div className="wgp-clubhouse__avatar-frame">
                {p.has_avatar_image || p.avatar_url ? (
                  <img
                    className="wgp-clubhouse__avatar"
                    src={p.has_avatar_image ? `${API_URL}/players/${p.id}/avatar` : p.avatar_url}
                    alt={p.name}
                  />
                ) : (
                  <div className="wgp-clubhouse__avatar-fallback">🏌️</div>
                )}
                <ChampionMark seasons={titles.get(p.id)} />
              </div>
              <div className="wgp-roster__name">{p.name}</div>
              <div className="wgp-roster__handicap">
                {isPendingHandicap(p.handicap_source) || p.handicap == null ? (
                  <span title="GHIN sync pending">Handicap Pending</span>
                ) : (
                  <>Handicap {p.handicap}</>
                )}
              </div>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};

export default PlayersRosterPage;
