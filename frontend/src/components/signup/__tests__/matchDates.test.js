import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { describe, expect, test } from 'vitest';
import { formatDateDisplay, getNextDateForDay, parseTimeToMinutes } from '../matchDates';

// Vitest serves this file over http, which Node cannot import. Point at the source file.
const matchDatesHref = pathToFileURL(
  path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../matchDates.js')
).href;

describe('getNextDateForDay', () => {
  test('Pacific evening returns the local calendar date, not the UTC one', () => {
    const script = `
      import { getNextDateForDay } from ${JSON.stringify(matchDatesHref)};
      // Sat Dec 12 2026, 5:30pm Pacific = Sun Dec 13 01:30 UTC.
      const saturdayEvening = new Date('2026-12-13T01:30:00.000Z');
      const failures = [];
      const check = (name, actual, expected) => {
        if (actual !== expected) failures.push(name + ': ' + actual + ' !== ' + expected);
      };
      check('local day is saturday', saturdayEvening.getDay(), 6);
      // Saturday (dayOfWeek 5, 0=Mon..6=Sun) is today locally: daysUntil 0 must stay Dec 12.
      check('today stays today', getNextDateForDay(5, saturdayEvening), '2026-12-12');
      // Sunday is tomorrow on the local calendar even though UTC is already Sunday.
      check('next sunday', getNextDateForDay(6, saturdayEvening), '2026-12-13');
      // What a toISOString().slice(0, 10) version would say for these two cases.
      const buggy = (dayOfWeek, today) => {
        const todayDay = (today.getDay() + 6) % 7;
        let daysUntil = dayOfWeek - todayDay;
        if (daysUntil < 0) daysUntil += 7;
        return new Date(today.getTime() + daysUntil * 86400000).toISOString().slice(0, 10);
      };
      check('utc version says tomorrow for today', buggy(5, saturdayEvening), '2026-12-13');
      check('utc version is a day late for sunday', buggy(6, saturdayEvening), '2026-12-14');
      if (failures.length) {
        console.error(failures.join('\\n'));
        process.exit(1);
      }
    `;
    const result = spawnSync(process.execPath, ['--input-type=module', '-e', script], {
      env: { ...process.env, TZ: 'America/Los_Angeles' },
      encoding: 'utf8',
    });
    expect(result.status, result.stderr || result.stdout).toBe(0);
  });

  test('today is the target day (daysUntil 0)', () => {
    const thursday = new Date(2026, 11, 10); // Thu Dec 10 2026
    expect(getNextDateForDay(3, thursday)).toBe('2026-12-10');
  });

  test('a day earlier in the week wraps to next week', () => {
    const thursday = new Date(2026, 11, 10); // Thu Dec 10 2026
    expect(getNextDateForDay(0, thursday)).toBe('2026-12-14'); // Monday
  });

  test('rolls over the month', () => {
    const monday = new Date(2026, 10, 30); // Mon Nov 30 2026
    expect(getNextDateForDay(5, monday)).toBe('2026-12-05'); // Saturday
  });

  test('rolls over the year', () => {
    const newYearsEve = new Date(2026, 11, 31); // Thu Dec 31 2026
    expect(getNextDateForDay(4, newYearsEve)).toBe('2027-01-01'); // Friday
  });
});

describe('parseTimeToMinutes', () => {
  test('parses AM/PM times', () => {
    expect(parseTimeToMinutes('4:30 PM')).toBe(16 * 60 + 30);
    expect(parseTimeToMinutes('7:30 AM')).toBe(7 * 60 + 30);
    expect(parseTimeToMinutes('12:00 PM')).toBe(12 * 60);
    expect(parseTimeToMinutes('12:00 AM')).toBe(0);
  });

  test('parses 24-hour times', () => {
    expect(parseTimeToMinutes('07:30')).toBe(7 * 60 + 30);
    expect(parseTimeToMinutes('17:45')).toBe(17 * 60 + 45);
  });

  test('empty input is 0', () => {
    expect(parseTimeToMinutes('')).toBe(0);
    expect(parseTimeToMinutes(null)).toBe(0);
    expect(parseTimeToMinutes(undefined)).toBe(0);
  });
});

describe('formatDateDisplay', () => {
  test('renders the local calendar date', () => {
    expect(formatDateDisplay('2026-12-12')).toMatch(/Sat, Dec 12/);
  });

  test('passes through unparseable input', () => {
    expect(formatDateDisplay('not-a-date')).toBe('not-a-date');
    expect(formatDateDisplay(null)).toBe('');
  });
});
