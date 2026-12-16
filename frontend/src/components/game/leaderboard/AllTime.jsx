import React, { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../../api/client';
import PlayerName from './PlayerName';
import { careerPath } from '../../../pages/CareerPage';
import { formatQuarters } from '../../../utils/quarters';
import { formatAverageQuarters } from '../../../utils/formatAverageQuarters';

const COLUMNS = [
  { key: 'rank', label: 'Rank' },
  { key: 'member', label: 'Player' },
  { key: 'total_quarters', label: 'Total' },
  { key: 'games_played', label: 'Games' },
  { key: 'average_per_game', label: 'Avg' },
  { key: 'seasons_played', label: 'Seasons' },
  { key: 'titles', label: 'Titles' },
  { key: 'best_season', label: 'Best season' },
];

function sortValue(entry, key) {
  if (key === 'titles') return entry.titles.length;
  if (key === 'best_season') return entry.best_season?.quarters ?? Number.NEGATIVE_INFINITY;
  if (key === 'member') return entry.member.toLowerCase();
  return entry[key];
}

function SortGlyph({ active, dir }) {
  return (
    <span className="ml-1 inline-flex flex-col leading-none" aria-hidden="true">
      <span className={active && dir === 'asc' ? 'text-blue-700' : 'text-gray-300'}>▲</span>
      <span className={active && dir === 'desc' ? 'text-blue-700' : 'text-gray-300'}>▼</span>
    </span>
  );
}

export default function AllTime() {
  const [showAll, setShowAll] = useState(false);
  const [retry, setRetry] = useState(0);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [sortKey, setSortKey] = useState('rank');
  const [sortDir, setSortDir] = useState('asc');

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError(null);
    api.GET('/data/leaderboard/all-time', { params: { query: { min_games: showAll ? 0 : 10 } } })
      .then(({ data: body, error: err }) => {
        if (cancelled) return;
        if (err) setError('Could not load the all-time leaderboard.');
        else setData(body);
      })
      .catch(() => { if (!cancelled) setError('Could not load the all-time leaderboard.'); });
    return () => { cancelled = true; };
  }, [showAll, retry]);

  const entries = useMemo(() => {
    if (!data?.players) return [];
    const sorted = [...data.players].sort((a, b) => {
      const av = sortValue(a, sortKey);
      const bv = sortValue(b, sortKey);
      const cmp = typeof av === 'string' ? av.localeCompare(bv) : av - bv;
      return sortDir === 'asc' ? cmp : -cmp;
    });
    return sorted;
  }, [data, sortKey, sortDir]);

  const onSort = (key) => {
    if (key === sortKey) {
      setSortDir((dir) => (dir === 'asc' ? 'desc' : 'asc'));
      return;
    }
    setSortKey(key);
    setSortDir(key === 'rank' || key === 'member' ? 'asc' : 'desc');
  };

  if (error) {
    return (
      <div className="p-8 text-center">
        <div className="text-red-600 mb-4">⚠️ {error}</div>
        <button type="button" onClick={() => setRetry((n) => n + 1)} className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700">
          Try Again
        </button>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="p-8 text-center">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-600 mx-auto mb-4" />
        <p className="text-gray-600">Loading all-time standings...</p>
      </div>
    );
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3 px-6 pt-4">
        <p className="text-sm text-gray-600">
          Every archived season plus the current one. Titles are completed-season wins; a tie shares the title.
        </p>
        <button
          type="button"
          aria-pressed={showAll}
          onClick={() => setShowAll((v) => !v)}
          className={`px-4 py-2 rounded-lg font-medium transition-colors ${
            showAll ? 'bg-green-700 text-white' : 'bg-green-100 text-green-800 hover:bg-green-200'
          }`}
        >
          {showAll ? 'Showing everyone' : `Show all (${data.hidden_count} more)`}
        </button>
      </div>
      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-gray-200">
          <thead className="bg-gray-50">
            <tr>
              {COLUMNS.map((column) => (
                <th key={column.key} className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  <button
                    type="button"
                    aria-label={`Sort by ${column.label}`}
                    onClick={() => onSort(column.key)}
                    className="inline-flex items-center uppercase tracking-wider hover:text-gray-900"
                  >
                    {column.label}
                    <SortGlyph active={sortKey === column.key} dir={sortDir} />
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="bg-white divide-y divide-gray-200">
            {entries.map((entry) => (
              <tr key={`${entry.member}-${entry.rank}`} className="hover:bg-gray-50">
                <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{entry.rank}</td>
                <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-gray-900">
                  {entry.player_id ? (
                    <PlayerName name={entry.member} playerId={entry.player_id} />
                  ) : (
                    // Archive-only players have no profile; their career page is name-keyed.
                    <Link to={careerPath(entry.member)} className="hover:text-blue-600 hover:underline">
                      {entry.member}
                    </Link>
                  )}
                </td>
                <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-gray-900">{formatQuarters(entry.total_quarters)}</td>
                <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{entry.games_played}</td>
                <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{formatAverageQuarters(entry.average_per_game) ?? '—'}</td>
                <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{entry.seasons_played}</td>
                <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                  {entry.titles.length > 0 ? `${entry.titles.length} 🏆 (${entry.titles.join(', ')})` : '—'}
                </td>
                <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                  {entry.best_season ? `${entry.best_season.season} (${formatQuarters(entry.best_season.quarters)})` : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
