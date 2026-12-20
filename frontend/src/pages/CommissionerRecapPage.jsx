import React, { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useAccessToken } from '../hooks/useAccessToken';
import { usePlayerProfile } from '../hooks/usePlayerProfile';
import { fetchJson } from '../services/fetchJson';
import { useTheme } from '../theme/Provider';

const COMMENTARY_MAX = 1000;

export default function CommissionerRecapPage() {
  const { weekStart } = useParams();
  const theme = useTheme();
  const { getToken } = useAccessToken();
  const { isCommissioner, isAdmin, loading: profileLoading } = usePlayerProfile();
  const allowed = isCommissioner === true || isAdmin === true;
  const [preview, setPreview] = useState(null);
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [pending, setPending] = useState(false);

  useEffect(() => {
    if (profileLoading || !allowed || !weekStart) return undefined;
    let cancelled = false;
    (async () => {
      try {
        const token = await getToken();
        const data = await fetchJson(`/commissioner/recap/${weekStart}`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (cancelled) return;
        setPreview(data);
        setText(data.own_text || '');
        setError('');
      } catch (err) {
        if (!cancelled) setError(err.status === 403 ? 'You are not authorized to view this page.' : (err.message || 'Could not load the recap preview.'));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [allowed, getToken, profileLoading, weekStart]);

  const locked = Boolean(preview?.locked);
  const others = (preview?.commentary || []).filter((entry) => !entry.mine);

  const save = async () => {
    if (locked || pending) return;
    setPending(true);
    setError('');
    setStatus('');
    try {
      const token = await getToken();
      await fetchJson(`/commissioner/recap/${weekStart}`, {
        method: 'PUT',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
      });
      const data = await fetchJson(`/commissioner/recap/${weekStart}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      setPreview(data);
      setText(data.own_text || '');
      setStatus('Commentary saved.');
    } catch (err) {
      setError(err.message || 'Could not save commentary.');
    } finally {
      setPending(false);
    }
  };

  const clear = async () => {
    if (locked || pending) return;
    setPending(true);
    setError('');
    setStatus('');
    try {
      const token = await getToken();
      await fetchJson(`/commissioner/recap/${weekStart}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await fetchJson(`/commissioner/recap/${weekStart}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      setPreview(data);
      setText('');
      setStatus('Commentary cleared.');
    } catch (err) {
      setError(err.message || 'Could not clear commentary.');
    } finally {
      setPending(false);
    }
  };

  if (profileLoading) {
    return <p style={{ padding: '24px', color: theme.colors.textSecondary }}>Loading…</p>;
  }

  if (!allowed) {
    return (
      <div style={{ padding: '24px', maxWidth: '640px', margin: '0 auto' }}>
        <h1 style={{ color: theme.colors.primary }}>Not authorized</h1>
        <p style={{ color: theme.colors.textSecondary }}>You are not authorized to view this page.</p>
      </div>
    );
  }

  const highlights = preview?.highlights;
  const fieldStyle = {
    width: '100%',
    boxSizing: 'border-box',
    minHeight: '140px',
    padding: '12px',
    borderRadius: '8px',
    border: `1px solid ${theme.colors.borderMedium}`,
    background: theme.colors.inputBackground,
    color: theme.colors.textPrimary,
    font: 'inherit',
  };

  return (
    <div style={{ padding: '24px', maxWidth: '720px', margin: '0 auto' }}>
      <h1 style={{ color: theme.colors.primary }}>Weekly recap commentary</h1>
      <p style={{ color: theme.colors.textSecondary }}>
        Review this week&apos;s recap and add a short note before it goes out.
      </p>
      {error ? <p role="alert" style={{ color: theme.colors.error || '#b91c1c' }}>{error}</p> : null}
      {status ? <p>{status}</p> : null}
      {locked ? (
        <p>Editing is locked because this week&apos;s recap has already been sent.</p>
      ) : null}

      <section style={{ ...theme.cardStyle, padding: '16px', marginBottom: '20px' }}>
        <h2>Recap preview</h2>
        {highlights ? (
          <>
            <p>
              {highlights.rounds} round{highlights.rounds === 1 ? '' : 's'}
              {highlights.courses?.length ? ` at ${highlights.courses.join(', ')}` : ''}
              {highlights.players?.length ? ` with ${highlights.players.length} players.` : '.'}
            </p>
            <ul>
              {highlights.biggest_round ? (
                <li>
                  Biggest round: {highlights.biggest_round.player}, {highlights.biggest_round.quarters} at{' '}
                  {highlights.biggest_round.course}
                </li>
              ) : null}
              {highlights.top_earner ? (
                <li>
                  Top earner: {highlights.top_earner.player}, {highlights.top_earner.quarters} over{' '}
                  {highlights.top_earner.rounds} round(s)
                </li>
              ) : null}
              {highlights.biggest_hole ? (
                <li>
                  Biggest hole: {highlights.biggest_hole.player} on #{highlights.biggest_hole.hole} at{' '}
                  {highlights.biggest_hole.course}
                </li>
              ) : null}
            </ul>
            {(highlights.stories || []).length ? (
              <>
                <h3>From the round stories</h3>
                {(highlights.stories || []).map((story) => (
                  <blockquote key={`${story.author}-${story.body}`}>
                    {story.body} — {story.author}
                  </blockquote>
                ))}
              </>
            ) : null}
          </>
        ) : (
          <p>No rounds recorded for this week yet.</p>
        )}
      </section>

      {others.length ? (
        <section style={{ marginBottom: '20px' }}>
          <h2>Other commentary</h2>
          {others.map((entry) => (
            <p key={entry.author_profile_id}>
              <strong>{entry.author_name}:</strong> {entry.text}
            </p>
          ))}
        </section>
      ) : null}

      <label htmlFor="recap-commentary">Your commentary</label>
      <textarea
        id="recap-commentary"
        value={text}
        maxLength={COMMENTARY_MAX}
        disabled={locked || pending}
        onChange={(event) => setText(event.target.value)}
        style={fieldStyle}
      />
      <p style={{ color: theme.colors.textSecondary }}>
        {text.length} / {COMMENTARY_MAX}
      </p>
      <div style={{ display: 'flex', gap: '12px' }}>
        <button type="button" onClick={save} disabled={locked || pending || !text.trim()}>
          Save
        </button>
        <button type="button" onClick={clear} disabled={locked || pending}>
          Clear
        </button>
      </div>
    </div>
  );
}
