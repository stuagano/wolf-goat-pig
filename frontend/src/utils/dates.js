/** Local calendar date as YYYY-MM-DD. A UTC ISO date is already tomorrow after 4pm Pacific. */
export function localISODate(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

/** A YYYY-MM-DD string as a local calendar date. Date-only strings are not UTC midnight. */
export function parseCalendarDate(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value ?? ''));
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const parsed = new Date(year, month - 1, day);
  if (parsed.getFullYear() !== year || parsed.getMonth() !== month - 1 || parsed.getDate() !== day) {
    return null;
  }
  return parsed;
}

export function formatDay(value) {
  const parsed = parseCalendarDate(value);
  if (!parsed) return value == null ? '' : String(value);
  return parsed.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

export function formatMonthYear(value) {
  const parsed = parseCalendarDate(value) || (value ? new Date(value) : null);
  if (!parsed || Number.isNaN(parsed.getTime())) return value == null ? '' : String(value);
  return parsed.toLocaleDateString('en-US', { month: 'short', year: 'numeric' });
}

/**
 * The next Sunday on the local calendar.
 * ifSunday "today" keeps a Sunday that is already today (the signup sheet).
 * ifSunday "next" moves a week ahead when today is Sunday (foursomes).
 */
export function upcomingSunday(from = new Date(), { ifSunday = 'next' } = {}) {
  const add = from.getDay() === 0 ? (ifSunday === 'today' ? 0 : 7) : 7 - from.getDay();
  return localISODate(new Date(from.getFullYear(), from.getMonth(), from.getDate() + add));
}

/** Signup sheet: this Sunday, including when today is Sunday. */
export function getNextSunday(from = new Date()) {
  return upcomingSunday(from, { ifSunday: 'today' });
}
