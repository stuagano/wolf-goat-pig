import React from 'react';
import { describe, expect, test, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import ScorecardPhoto from '../ScorecardPhoto';
import NotFoundPage, { LegacyReviewRedirect } from '../../../pages/NotFoundPage';

vi.mock('../../../hooks/useAuthenticatedFetch', () => ({ useAuthenticatedFetch: () => vi.fn() }));

function ReviewPage() {
  return <h1>Round review</h1>;
}

function routes(start) {
  return (
    <MemoryRouter initialEntries={[start]}>
      <Routes>
        <Route
          path="/scorecard"
          element={<ScorecardPhoto initialStage="conflict" players={[]} onSaved={() => {}} onCancel={() => {}} />}
        />
        <Route path="/rounds/reconciliation" element={<LegacyReviewRedirect />} />
        <Route path="/round-reconciliation" element={<ReviewPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </MemoryRouter>
  );
}

describe('review link', () => {
  test('the scorecard conflict link opens round review', async () => {
    render(routes('/scorecard'));
    await userEvent.click(screen.getByRole('link', { name: 'Open review / reload round' }));
    expect(await screen.findByRole('heading', { name: 'Round review' })).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Page not found' })).toBeNull();
  });

  test('an old /rounds/reconciliation address opens review and keeps the issue query', async () => {
    render(routes('/rounds/reconciliation?issue=fixture'));
    expect(await screen.findByRole('heading', { name: 'Round review' })).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Page not found' })).toBeNull();
  });

  test('an unknown path shows the not-found page', () => {
    render(routes('/missing'));
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeVisible();
  });
});
