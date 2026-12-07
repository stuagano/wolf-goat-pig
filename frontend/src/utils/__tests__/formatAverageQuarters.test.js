import { describe, expect, test } from 'vitest';
import { formatAverageQuarters, roundAverageQuarters } from '../formatAverageQuarters';

describe('roundAverageQuarters', () => {
  test('rounds to the nearest whole number, half away from zero', () => {
    // Jeff Green: 397 / 23.
    expect(roundAverageQuarters(17.26086956521739)).toBe(17);
    expect(roundAverageQuarters(17.5)).toBe(18);
    expect(roundAverageQuarters(-17.5)).toBe(-18);
    expect(roundAverageQuarters(-17.26)).toBe(-17);
    expect(roundAverageQuarters(0)).toBe(0);
    expect(roundAverageQuarters(-0.2)).toBe(0);
  });

  test('leaves a missing average unavailable', () => {
    expect(roundAverageQuarters(null)).toBeNull();
    expect(roundAverageQuarters(undefined)).toBeNull();
    expect(roundAverageQuarters(Number.NaN)).toBeNull();
  });
});

describe('formatAverageQuarters', () => {
  test('uses the same plus sign as a positive quarters total', () => {
    expect(formatAverageQuarters(17.26086956521739)).toBe('+17');
    expect(formatAverageQuarters(17.5)).toBe('+18');
    expect(formatAverageQuarters(-17.5)).toBe('-18');
    expect(formatAverageQuarters(0)).toBe('+0');
    expect(formatAverageQuarters(null)).toBeNull();
  });
});
