import React, { useState } from 'react';
import { apiConfig } from '../../config/api.config';

const API_URL = apiConfig.baseUrl;

// A handicap_source of "default" is the 18.0 placeholder. A missing source is
// the same: the page must not present it as a real index.
const isPendingHandicap = (source) => !source || source === 'default';

const formatGhinFreshness = (iso) => {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
};

const errorDetail = (data, status) => {
  if (typeof data?.detail === 'string' && data.detail) return data.detail;
  return `Handicap sync failed (${status})`;
};

/**
 * Saved handicap for a profile. A player who already has a GHIN number is
 * shown from that record and refreshed with sync-player-handicap. This
 * component never searches GHIN by name.
 */
export default function ProfileHandicap({
  playerId,
  handicap,
  handicapSource,
  ghinId,
  ghinLastUpdated,
  canRefresh,
  getToken,
  onSynced,
}) {
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const pending = isPendingHandicap(handicapSource) || handicap == null;
  const freshness = handicapSource === 'ghin' ? formatGhinFreshness(ghinLastUpdated) : null;

  const refresh = async () => {
    setRefreshing(true);
    setError(null);
    try {
      const token = await getToken();
      const res = await fetch(`${API_URL}/ghin/sync-player-handicap/${playerId}`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(errorDetail(data, res.status));
      if (onSynced) await onSynced();
    } catch (e) {
      setError(e.message || 'Handicap sync failed');
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <>
      {pending ? (
        <span title="GHIN sync pending">
          Handicap <strong>Pending</strong>
          <span style={{ marginLeft: 4, fontSize: 12, opacity: 0.7 }}>(GHIN sync pending)</span>
        </span>
      ) : (
        <span>
          Handicap <strong>{handicap}</strong>
          {freshness && (
            <span style={{ marginLeft: 4, fontSize: 12, opacity: 0.7 }}>(GHIN · {freshness})</span>
          )}
        </span>
      )}
      {ghinId && (
        <span>
          GHIN <strong>{ghinId}</strong>
        </span>
      )}
      {canRefresh && ghinId && (
        <button
          type="button"
          onClick={refresh}
          disabled={refreshing}
          style={{ padding: '2px 8px', borderRadius: 6, border: '1px solid #d1d5db', background: '#fff', cursor: 'pointer' }}
        >
          {refreshing ? 'Refreshing...' : 'Refresh from GHIN'}
        </button>
      )}
      {error && <span role="alert">{error}</span>}
    </>
  );
}
