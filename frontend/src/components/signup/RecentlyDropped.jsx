import React from 'react';

export function formatDroppedAt(iso) {
  if (!iso) return '';
  const stamp = /Z$|[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`;
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Los_Angeles',
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  }).formatToParts(new Date(stamp));
  const value = (type) => parts.find((part) => part.type === type)?.value || '';
  return `${value('weekday')} ${value('month')} ${value('day')}, ${value('hour')}:${value('minute')} ${value('dayPeriod')} PT`;
}

const RecentlyDropped = ({ players }) => {
  if (!players?.length) return null;

  return (
    <section aria-label="Recently dropped" style={{ marginBottom: '16px' }}>
      <h3 style={{
        margin: '0 0 8px',
        fontSize: '15px',
        fontWeight: '700',
        color: '#1f2937',
      }}>
        Recently dropped
      </h3>
      <ul
        aria-label="Recently dropped players"
        style={{
          listStyle: 'none',
          margin: 0,
          padding: '8px 12px',
          background: '#f9fafb',
          border: '1px solid #e5e7eb',
          borderRadius: '8px',
        }}
      >
        {players.map((player) => {
          const droppedAt = player.dropped_at && (/Z$|[+-]\d{2}:\d{2}$/.test(player.dropped_at)
            ? player.dropped_at : `${player.dropped_at}Z`);
          return (
            <li
              key={`${player.player_name}-${player.dropped_at}`}
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                gap: '12px',
                padding: '6px 0',
                fontSize: '14px',
                color: '#374151',
              }}
            >
              <span style={{ fontWeight: '600' }}>{player.player_name}</span>
              {droppedAt && (
                <time dateTime={droppedAt} style={{ color: '#6b7280', whiteSpace: 'nowrap' }}>
                  {formatDroppedAt(player.dropped_at)}
                </time>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
};

export default RecentlyDropped;
