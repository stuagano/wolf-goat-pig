import { localISODate, parseCalendarDate } from '../../utils/dates.js';

/** Next occurrence of a day-of-week (0=Mon, 6=Sun) as a local calendar date. */
export function getNextDateForDay(dayOfWeek, today = new Date()) {
  const todayDay = (today.getDay() + 6) % 7;
  let daysUntil = dayOfWeek - todayDay;
  if (daysUntil < 0) daysUntil += 7;
  const next = new Date(today.getFullYear(), today.getMonth(), today.getDate() + daysUntil);
  return localISODate(next);
}

/** "4:30 PM" or "07:30" as minutes since midnight. */
export function parseTimeToMinutes(timeStr) {
  if (!timeStr) return 0;
  const ampm = timeStr.match(/(\d+):(\d+)\s*(AM|PM)/i);
  if (ampm) {
    let hours = parseInt(ampm[1], 10);
    const minutes = parseInt(ampm[2], 10);
    if (ampm[3].toUpperCase() === 'PM' && hours !== 12) hours += 12;
    if (ampm[3].toUpperCase() === 'AM' && hours === 12) hours = 0;
    return hours * 60 + minutes;
  }
  const clock = timeStr.match(/(\d+):(\d+)/);
  return clock ? parseInt(clock[1], 10) * 60 + parseInt(clock[2], 10) : 0;
}

export function formatDateDisplay(dateStr) {
  const parsed = parseCalendarDate(dateStr);
  if (!parsed) return dateStr == null ? '' : String(dateStr);
  return parsed.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
}
