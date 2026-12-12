import React, { useEffect, useState } from 'react';
import { Link, Navigate, useParams, useSearchParams } from 'react-router-dom';
import { apiFetch } from '../api/http';
import RoundDiscussion from '../components/game/RoundDiscussion';
import { readRoundResponse, reviewUrl } from '../services/roundIdentity';
import { formatQuarters } from '../utils/quarters';
import '../styles/clubhouse-theme.css';
import './RoundStoryPage.css';

function storyUrl(date, group, location) {
  const query = new URLSearchParams({ location });
  return `/data/rounds/${encodeURIComponent(date)}/${encodeURIComponent(group || '')}?${query}`;
}

function quartersTone(quarters) {
  const value = Number(quarters);
  if (!Number.isFinite(value) || value === 0) return '';
  return value > 0 ? ' wgp-round-story__quarters--win' : ' wgp-round-story__quarters--loss';
}

function SheetRound({ story, round }) {
  const year = (story.date_sortable || '').slice(0, 4);
  const heading = [story.date, year].filter(Boolean).join(' ');
  const where = [story.group ? `Group ${story.group}` : '', story.location].filter(Boolean).join(' at ');
  const players = [...(story.players || [])].sort((a, b) => (Number(b.quarters) || 0) - (Number(a.quarters) || 0));
  return (
    <main className="wgp-clubhouse wgp-round-story">
      <div className="wgp-clubhouse__inner wgp-round-story__inner">
        <p className="wgp-round-story__back"><Link to="/leaderboard">Back to the leaderboard</Link></p>
        <header className="wgp-round-story__header">
          <h1 className="wgp-round-story__title">{heading}</h1>
          {where && <p className="wgp-round-story__where">{where}</p>}
        </header>
        <section className="wgp-clubhouse__section" aria-label="Results">
          <h2 className="wgp-clubhouse__section-title">
            Results <span className="wgp-clubhouse__section-count">({players.length})</span>
          </h2>
          <ol className="wgp-round-story__players">
            {players.map((player, index) => (
              <li className="wgp-round-story__player" key={`${player.player_id || 'player'}-${player.member}-${index}`}>
                <span className="wgp-round-story__rank" aria-hidden="true">{index + 1}</span>
                {player.player_id
                  ? <Link className="wgp-round-story__name" to={`/players/${player.player_id}`}>{player.member}</Link>
                  : <span className="wgp-round-story__name">{player.member}</span>}
                <span className={`wgp-round-story__quarters${quartersTone(player.quarters)}`}>
                  {formatQuarters(player.quarters)}
                </span>
              </li>
            ))}
          </ol>
        </section>
        <div className="wgp-clubhouse__section wgp-round-story__discussion">
          <RoundDiscussion round={round} />
        </div>
      </div>
    </main>
  );
}

function Framed({ children }) {
  return (
    <main className="wgp-clubhouse wgp-round-story">
      <div className="wgp-clubhouse__inner wgp-round-story__inner">{children}</div>
    </main>
  );
}

export default function RoundStoryPage() {
  const { date, group } = useParams();
  const [params] = useSearchParams();
  const location = params.get('location') || '';
  const [result, setResult] = useState(null);
  const [story, setStory] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let cancelled = false;
    setResult(null);
    setStory(null);
    setError('');
    const query = new URLSearchParams({ date, group: group || '', location });
    // A saved game opens the scorecard and does not read the sheet. When the
    // alias is still out, the foursome read starts on the next turn.
    let openedGame = false;
    let started = false;
    const openStory = () => {
      if (cancelled || started || openedGame) return;
      started = true;
      apiFetch(storyUrl(date, group, location))
        .then(readRoundResponse)
        .then((sheet) => { if (!cancelled && !openedGame) setStory(sheet); })
        .catch((err) => { if (!cancelled && !openedGame) setError(err.message); });
    };
    apiFetch(reviewUrl(`/aliases?${query}`))
      .then(readRoundResponse)
      .then((aliases) => {
        if (cancelled) return;
        const ids = aliases?.game_ids || [];
        if (ids.length) {
          openedGame = true;
          setResult(aliases);
          return;
        }
        openStory();
      })
      .catch(() => openStory());
    const timer = setTimeout(openStory, 0);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [date, group, location]);
  if (result?.status === 'resolved' && result.game_ids.length === 1) {
    return <Navigate replace to={`/game/${encodeURIComponent(result.game_ids[0])}`} />;
  }
  if (error) return <Framed><p role="alert">{error}</p></Framed>;
  if (story) return <SheetRound story={story} round={{ date, group, location }} />;
  if (!result) return <Framed><p className="wgp-clubhouse__empty">Loading round…</p></Framed>;
  return (
    <Framed>
      <section className="wgp-clubhouse__section">
        <h1 className="wgp-clubhouse__section-title">Ambiguous round link</h1>
        <p>This old link refers to multiple games. Identity review is required; no scores or discussion have been assigned by guesswork.</p>
        <ul className="wgp-round-story__games">
          {result.game_ids.map(id => (
            <li key={id}><Link to={`/game/${encodeURIComponent(id)}`}>Game {id}</Link></li>
          ))}
        </ul>
        <Link to="/round-reconciliation">Review identity issues</Link>
      </section>
    </Framed>
  );
}
