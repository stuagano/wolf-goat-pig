import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import HeadToHeadPage from '../HeadToHeadPage';
import { api } from '../../api/client';

vi.mock('../../api/client', () => ({ api: { GET: vi.fn() } }));

const pair = {
  player_a: { member: 'Steve Sutorius', player_id: 25 },
  player_b: { member: 'Allen Avery', player_id: 3 },
  record: { wins: 95, losses: 53, ties: 0 },
  games_together: 148,
  net_quarters: 9062,
  seasons: [
    { season: '2025-2026', wins: 12, losses: 8, ties: 0, games: 20, net_quarters: 1200 },
    { season: '2024-2025', wins: 10, losses: 9, ties: 0, games: 19, net_quarters: 300 },
  ],
  recent_games: [
    { date: '2026-07-20', season: '2026-2027', player_a_score: 10, player_b_score: 4, winner: 'a' },
    { date: '2026-07-13', season: '2026-2027', player_a_score: -2, player_b_score: 6, winner: 'b' },
  ],
};

const roster = {
  players: [
    { member: 'Allen Avery', player_id: 3 },
    { member: 'Steve Sutorius', player_id: 25 },
  ],
};

function mockApi(pairResult = { data: pair }) {
  api.GET.mockImplementation((path) => {
    if (path === '/data/leaderboard/all-time') return Promise.resolve({ data: roster });
    return Promise.resolve(pairResult);
  });
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/head-to-head/Steve%20Sutorius/Allen%20Avery']}>
      <Routes>
        <Route path="/head-to-head/:playerA/:playerB" element={<HeadToHeadPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

test('renders the record, net, seasons, and recent games', async () => {
  mockApi();
  renderPage();
  expect(await screen.findByText('95-53 in 148 games')).toBeTruthy();
  expect(screen.getByText('Steve Sutorius vs Allen Avery')).toBeTruthy();
  expect(screen.getByText('+9062')).toBeTruthy();
  expect(screen.getByText('2025-2026')).toBeTruthy();
  expect(screen.getByText('2024-2025')).toBeTruthy();
  expect(screen.getByText('Jul 20, 2026')).toBeTruthy();
  expect(screen.getByText('+1200')).toBeTruthy();
  expect(api.GET).toHaveBeenCalledWith('/data/rivalries/{player}/head-to-head/{opponent}', {
    params: { path: { player: 'Steve Sutorius', opponent: 'Allen Avery' } },
  });
});

test('changing the opponent select navigates to the new pairing', async () => {
  mockApi();
  renderPage();
  await screen.findByText('95-53 in 148 games');
  fireEvent.change(screen.getByLabelText('Opponent'), { target: { value: 'Steve Sutorius' } });
  expect(api.GET).toHaveBeenCalledWith('/data/rivalries/{player}/head-to-head/{opponent}', {
    params: { path: { player: 'Steve Sutorius', opponent: 'Steve Sutorius' } },
  });
});

test('shows the empty state when the pair has no shared games', async () => {
  mockApi({
    data: {
      player_a: { member: 'Steve Sutorius', player_id: 25 },
      player_b: { member: 'Allen Avery', player_id: 3 },
      record: { wins: 0, losses: 0, ties: 0 },
      games_together: 0,
      net_quarters: 0,
      seasons: [],
      recent_games: [],
    },
  });
  renderPage();
  expect(await screen.findByText(/have not shared a game yet/)).toBeTruthy();
});

test('shows the error state for an unknown pairing', async () => {
  mockApi({ error: { status: 404 } });
  renderPage();
  expect(await screen.findByText(/No head-to-head record for that pairing/)).toBeTruthy();
});
