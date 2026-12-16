import React from 'react';
import { test, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import ScorecardReview from '../ScorecardReview';

const unbalancedExtraction = {
  players: [{ name: 'SS' }, { name: 'CK' }],
  running_totals: [
    { player_index: 0, hole: 1, value: 182, confidence: 1 },
    { player_index: 1, hole: 1, value: -182, confidence: 1 },
    { player_index: 0, hole: 2, value: 186, confidence: 1 },
    { player_index: 1, hole: 2, value: -182, confidence: 1 },
    // Later holes omitted = blank carry columns (valid); flags only target hole 2.
  ],
};

function renderReview() {
  render(
    <ScorecardReview
      extraction={unbalancedExtraction}
      players={[]}
      mode="new-round"
      rosterNames={[]}
      pickedPlayers={['SS', 'CK']}
      onConfirm={() => {}}
      onCancel={() => {}}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: /hole-by-hole/i }));
}

test('shows zero-sum flag messages for unbalanced holes', () => {
  renderReview();
  const banner = screen.getByTestId('zero-sum-flags');
  expect(banner.textContent).toMatch(/Hole 2 is off by/);
  expect(banner.textContent).toMatch(/SS went from/);
});

test('use suggested value applies the correction and clears the flag', () => {
  renderReview();
  fireEvent.click(screen.getByRole('button', { name: /use suggested value/i }));
  expect(screen.queryByTestId('zero-sum-flags')).toBeNull();
  expect(screen.getByLabelText('SS hole 2 running total')).toHaveValue(182);
});
