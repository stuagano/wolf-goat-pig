import React, { useState } from 'react';
import { useAuth0 } from '@auth0/auth0-react';
import { api } from '../../api/client';
import { errorDetail } from '../../api/http';
import { acquireAccessToken, apiTokenOptions } from '../../services/authToken';

/**
 * Admin-only: move one existing sign-up in the day's order.
 *   PATCH /signups/admin/{signup_id}/signup-time {signup_time}
 * The input is local time and is sent as UTC.
 */
const authHeaders = async getAccessTokenSilently => ({
  Authorization: `Bearer ${await acquireAccessToken(getAccessTokenSilently, apiTokenOptions)}`,
});

function toDatetimeLocal(iso) {
  if (!iso) return '';
  const normalized = /Z$|[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const textButton = {
  background: 'none',
  border: 'none',
  padding: 0,
  cursor: 'pointer',
  fontSize: '11px',
  fontWeight: 600,
  textDecoration: 'underline',
};

export default function AdminEditSignupTime({ signupId, playerName, signupTime, onSaved }) {
  const { getAccessTokenSilently } = useAuth0();
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);

  const save = async () => {
    if (!value) return;
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) {
      setMessage('Signup time is not a valid date.');
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const { error } = await api.PATCH('/signups/admin/{signup_id}/signup-time', {
        headers: await authHeaders(getAccessTokenSilently),
        params: { path: { signup_id: signupId } },
        body: { signup_time: parsed.toISOString() },
      });
      if (error) throw new Error(errorDetail(error) || 'Could not update that signup time');
      setOpen(false);
      setValue('');
      onSaved?.();
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => { setValue(toDatetimeLocal(signupTime)); setOpen(true); setMessage(null); }}
        aria-label={`Edit signup time for ${playerName}`}
        style={{ ...textButton, color: '#2d5016', display: 'block', marginTop: '2px' }}
      >
        Edit time
      </button>
    );
  }

  return (
    <span style={{ display: 'flex', gap: '6px', alignItems: 'center', flexWrap: 'wrap', marginTop: '4px' }}>
      <input
        type="datetime-local"
        aria-label={`Signup time for ${playerName}`}
        value={value}
        onChange={e => setValue(e.target.value)}
        disabled={busy}
        style={{ padding: '3px 6px', border: '1px solid #d1d5db', borderRadius: '4px', fontSize: '12px' }}
      />
      <button
        type="button"
        onClick={save}
        disabled={busy || !value}
        aria-label="Save signup time"
        style={{ ...textButton, color: '#2d5016', opacity: busy || !value ? 0.5 : 1 }}
      >
        {busy ? 'Saving…' : 'Save'}
      </button>
      <button
        type="button"
        onClick={() => { setOpen(false); setMessage(null); }}
        disabled={busy}
        style={{ ...textButton, color: '#6b7280' }}
      >
        Cancel
      </button>
      {message && (
        <span role="alert" style={{ color: '#b91c1c', fontSize: '11px' }}>{message}</span>
      )}
    </span>
  );
}
