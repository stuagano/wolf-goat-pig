import { describe, expect, test } from 'vitest';
import { buildZeroSumFlags, signedCellValue } from '../zeroSumFlags';

const players = (...names) => names.map((name) => ({ name }));
const rt = (pi, hole, value, circled = false) => ({
  player_index: pi,
  hole,
  value,
  is_circled: circled,
});

describe('zeroSumFlags', () => {
  test('signedCellValue handles both representations', () => {
    expect(signedCellValue({ value: 40, is_circled: true })).toBe(-40);
    expect(signedCellValue({ value: -40, is_circled: true })).toBe(-40);
    expect(signedCellValue({ value: 40, is_circled: false })).toBe(40);
  });

  test('blank column is valid carry', () => {
    const flags = buildZeroSumFlags(players('A', 'B'), [
      rt(0, 1, 10),
      rt(1, 1, -10),
      rt(0, 3, 20),
      rt(1, 3, -20),
    ]);
    expect(flags).toEqual([]);
  });

  test('carried-forward imbalance reported once', () => {
    const flags = buildZeroSumFlags(players('SS', 'CK'), [
      rt(0, 1, 100),
      rt(1, 1, -100),
      rt(0, 2, 104),
      rt(1, 2, -100),
      rt(0, 3, 90),
      rt(1, 3, -86),
    ]);
    const holes = flags.map((f) => f.hole);
    expect(holes).toContain(2);
    expect(holes).not.toContain(3);
  });

  test('single player mismatch suggests correction', () => {
    const flags = buildZeroSumFlags(players('SS', 'CK'), [
      rt(0, 1, 182),
      rt(1, 1, -182),
      rt(0, 2, 186),
      rt(1, 2, -182),
    ]);
    expect(flags[0].kind).toBe('single_player');
    expect(flags[0].suggested_value).toBe(182);
    expect(flags[0].player_name).toBe('SS');
  });

  test('sign flip preferred when it fixes', () => {
    const flags = buildZeroSumFlags(players('A', 'B'), [
      rt(0, 1, 10),
      rt(1, 1, -10),
      rt(0, 2, 20, false),
      rt(1, 2, 20),
    ]);
    expect(flags[0].kind).toBe('sign_flip');
    expect(flags[0].suggested_value).toBe(-20);
  });
});
