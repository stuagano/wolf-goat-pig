import { formatQuarters } from './quarters';

/**
 * Display an average-quarters ratio as a whole number.
 *
 * The API keeps the exact ratio (397 / 23 is 17.2608...). Half rounds away
 * from zero, the same rule as Number#toFixed: 17.5 -> 18 and -17.5 -> -18.
 * Math.round is not that rule (Math.round(-1.5) === -1).
 *
 * @param {number|string|null|undefined} value
 * @returns {number|null}
 */
export function roundAverageQuarters(value) {
  if (value == null || value === '') return null;
  const n = Number(value);
  if (!Number.isFinite(n)) return null;
  const sign = n < 0 ? -1 : 1;
  const rounded = sign * Math.round(Math.abs(n));
  // Math.round(0.2) * -1 is -0. Display that as zero, not a negative zero.
  return rounded === 0 ? 0 : rounded;
}

/**
 * Signed whole-number average, matching the quarters total ("+17", "-3", "0").
 *
 * @param {number|string|null|undefined} value
 * @returns {string|null}
 */
export function formatAverageQuarters(value) {
  const rounded = roundAverageQuarters(value);
  if (rounded == null) return null;
  return formatQuarters(rounded);
}
