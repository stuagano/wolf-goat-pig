import React, { useEffect, useState } from 'react';
import { Link, Navigate, useParams, useSearchParams } from 'react-router-dom';
import { apiConfig } from '../config/api.config';
import { readRoundResponse, reviewUrl } from '../services/roundIdentity';
import { formatQuarters } from '../utils/quarters';
import '../styles/clubhouse-theme.css';

function storyUrl(date, group, location) {
  const query = new URLSearchParams({ location });
  return `${apiConfig.baseUrl}/data/rounds/${encodeURIComponent(date)}/${encodeURIComponent(group || '')}?${query}`;
}

function SheetRound({ story }) {
  const year = (story.date_sortable || '').slice(0, 4);
  const heading = [story.date, year].filter(Boolean).join(' ');
  const where = [story.group ? `Group ${story.group}` : '', story.location].filter(Boolean).join(' at ');
  const comments = story.comments || [];
  const reactions = story.reactions || [];
  return (
    <main className="wgp-clubhouse">
      <div className="wgp-clubhouse__inner">
        <p><Link to="/leaderboard">Back to the leaderboard</Link></p>
        <h1>{heading}</h1>
        {where && <p>{where}</p>}
        <ul>
          {(story.players || []).map((player, index) => (
            <li key={`${player.player_id || 'sheet'}-${player.member}-${index}`}>
              {player.player_id
                ? <Link to={`/players/${player.player_id}`}>{player.member}</Link>
                : player.member}
              {' '}
              <span>{formatQuarters(player.quarters)}</span>
            </li>
          ))}
        </ul>
        {reactions.length > 0 && (
          <p>
            {reactions.map((reaction) => (
              <span key={reaction.emoji}>{reaction.emoji} {reaction.count} </span>
            ))}
          </p>
        )}
        {comments.length > 0 && (
          <ul>
            {comments.map((comment) => (
              <li key={comment.id}>
                <strong>{comment.author_name}</strong>
                <p>{comment.body}</p>
              </li>
            ))}
          </ul>
        )}
      </div>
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
      fetch(storyUrl(date, group, location))
        .then(readRoundResponse)
        .then((sheet) => { if (!cancelled && !openedGame) setStory(sheet); })
        .catch((err) => { if (!cancelled && !openedGame) setError(err.message); });
    };
    fetch(reviewUrl(`/aliases?${query}`))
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
  if (error) return <p role="alert">{error}</p>;
  if (story) return <SheetRound story={story} />;
  if (!result) return <p>Loading round…</p>;
  return <main><h1>Ambiguous round link</h1><p>This old link refers to multiple games. Identity review is required; no scores or discussion have been assigned by guesswork.</p>
    <ul>{result.game_ids.map(id => <li key={id}><Link to={`/game/${encodeURIComponent(id)}`}>Game {id}</Link></li>)}</ul>
    <Link to="/round-reconciliation">Review identity issues</Link>
  </main>;
}
