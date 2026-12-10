import React from 'react';
import { formatAverageQuarters } from '../../utils/formatAverageQuarters';
import { formatQuarters as formatSignedQuarters } from '../../utils/quarters';
import { shortSeason } from './championMark';

const formatQuarters = (value) => (value == null ? '—' : formatSignedQuarters(value));

const formatFinish = (line) => {
  if (line.finish == null) return '—';
  const place = `${line.tied ? 'T' : ''}${line.finish}`;
  return line.field_size ? `${place} of ${line.field_size}` : place;
};

/**
 * The back of the card: one row per season, then the career total.
 * The scoreboard above this table stays the current season.
 */
export default function SeasonLines({ lines, championships }) {
  const rows = Array.isArray(lines) ? lines : [];
  const titles = Array.isArray(championships) ? championships : [];
  if (rows.length === 0 && titles.length === 0) return null;
  return (
    <div className="wgp-clubhouse__section">
      <span className="wgp-clubhouse__section-title">Season by season</span>
      {titles.length > 0 && (
        <p className="wgp-profile__champion-years">
          Champion: {titles.map(shortSeason).join(', ')}
        </p>
      )}
      {rows.length > 0 && (
        <div className="wgp-season-card-wrap">
          <table className="wgp-season-card">
            <thead>
              <tr>
                <th>Season</th>
                <th>Rounds</th>
                <th>Quarters</th>
                <th>Avg</th>
                <th>Best</th>
                <th>Worst</th>
                <th>Finish</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((line) => (
                <tr key={line.season} className={line.season === 'Career' ? 'wgp-season-card__career' : undefined}>
                  <td>
                    {shortSeason(line.season)}
                    {line.current ? ' · current' : ''}
                  </td>
                  <td>{line.rounds}</td>
                  <td className={line.quarters >= 0 ? 'wgp-profile__score--win' : 'wgp-profile__score--loss'}>
                    {formatQuarters(line.quarters)}
                  </td>
                  <td>{formatAverageQuarters(line.average) ?? '—'}</td>
                  <td>{formatQuarters(line.best)}</td>
                  <td>{formatQuarters(line.worst)}</td>
                  <td>{formatFinish(line)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
