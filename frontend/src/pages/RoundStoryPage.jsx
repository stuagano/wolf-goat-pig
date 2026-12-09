import React, { useEffect, useState } from 'react';
import { Link, Navigate, useParams, useSearchParams } from 'react-router-dom';
import { apiConfig } from '../config/api.config';
import { formatQuarters, readRoundResponse, reviewUrl } from '../services/roundIdentity';

function storyUrl(date, group, location) {
  const query = new URLSearchParams({ location });
  return `${apiConfig.baseUrl}/data/rounds/${encodeURIComponent(date)}/${encodeURIComponent(group || '')}?${query}`;
}

function SheetRound({ story }) {
  const year = (story.date_sortable || '').slice(0, 4);
  const heading = [story.date, year].filter(Boolean).join(' ');
  const where = [story.group ? `Group ${story.group}` : '', story.location].filter(Boolean).join(' at ');
  return (
    <main>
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
    fetch(reviewUrl(`/aliases?${query}`))
      .then(readRoundResponse)
      .then(async data => {
        if (cancelled) return;
        const ids = data.game_ids || [];
        // A sheet or archive row has no saved game. The date, group, and
        // course still identify it on the rounds list.
        if (!ids.length) {
          const sheet = await fetch(storyUrl(date, group, location)).then(readRoundResponse);
          if (!cancelled) setStory(sheet);
          return;
        }
        setResult(data);
      })
      .catch(err => { if (!cancelled) setError(err.message); });
    return () => { cancelled = true; };
  }, [date, group, location]);
  if (error) return <p role="alert">{error}</p>;
  if (story) return <SheetRound story={story} />;
  if (!result) return <p>Loading round…</p>;
  if (result.status === 'resolved' && result.game_ids.length === 1) return <Navigate replace to={`/game/${encodeURIComponent(result.game_ids[0])}`} />;
  return <main><h1>Ambiguous round link</h1><p>This old link refers to multiple games. Identity review is required; no scores or discussion have been assigned by guesswork.</p>
    <ul>{result.game_ids.map(id => <li key={id}><Link to={`/game/${encodeURIComponent(id)}`}>Game {id}</Link></li>)}</ul>
    <Link to="/round-reconciliation">Review identity issues</Link>
  </main>;
}
