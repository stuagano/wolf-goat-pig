import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { describe, expect, test } from 'vitest';
import { formatDay, formatMonthYear, parseCalendarDate } from '../dates';

// Vitest serves this file over http, which Node cannot import. Point at the source file.
const datesHref = pathToFileURL(path.resolve(process.cwd(), 'src/utils/dates.js')).href;

describe('local calendar dates', () => {
  test('Saturday 5:30pm Pacific stays Saturday and the next Sunday is the next day', () => {
    const script = `
      import { localISODate, getNextSunday, upcomingSunday } from ${JSON.stringify(datesHref)};
      const saturdayEvening = new Date('2026-12-13T01:30:00.000Z');
      const sundayEvening = new Date('2026-12-14T01:30:00.000Z');
      const failures = [];
      const check = (name, actual, expected) => {
        if (actual !== expected) failures.push(name + ': ' + actual + ' !== ' + expected);
      };
      check('saturday', saturdayEvening.getDay(), 6);
      check('local saturday', localISODate(saturdayEvening), '2026-12-12');
      check('utc rolls forward', saturdayEvening.toISOString().slice(0, 10), '2026-12-13');
      check('next sunday', getNextSunday(saturdayEvening), '2026-12-13');
      check('sunday stays today', getNextSunday(sundayEvening), '2026-12-13');
      check('foursomes skips this sunday', upcomingSunday(sundayEvening), '2026-12-20');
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

  test('a date-only string is that calendar day', () => {
    const parsed = parseCalendarDate('2026-12-12');
    expect(parsed.getFullYear()).toBe(2026);
    expect(parsed.getMonth()).toBe(11);
    expect(parsed.getDate()).toBe(12);
    expect(parseCalendarDate('2026-02-31')).toBeNull();
    expect(formatDay('2026-12-12')).toMatch(/Dec 12, 2026/);
    expect(formatMonthYear('2026-12-12')).toMatch(/Dec 2026/);
  });
});
