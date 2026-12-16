import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import CareerPage from '../CareerPage';
import { api } from '../../api/client';

vi.mock('../../api/client', () => ({ api: { GET: vi.fn() } }));

const career = {
  member: 'Terry Fuerst',
  player_id: 5,
  total_quarters: 6856,
  games_played: 437,
  average_per_game: 15.7,
  seasons_played: 9,
  titles: ['2018-2019'],
  best_season: { season: '2018-2019', quarters: 2100 },
  current_season: '2026-2027',
  seasons: [
    {
      season: '2017-2018', games: 40, quarters: 800, average: 20,
      rank: 2, tied: false, field_size: 30, title: false, cumulative_quarters: 800,
    },
    {
      season: '2018-2019', games: 45, quarters: 2100, average: 46.7,
      rank: 1, tied: false, field_size: 32, title: true, cumulative_quarters: 2900,
    },
  ],
  streaks: { longest_win: 15, longest_losing: 5, current_type: 'loss', current_length: 3 },
  best_game: { quarters: 320, date: '2019-03-02', season: '2018-2019' },
  worst_game: { quarters: -210, date: '2018-01-14', season: '2017-2018' },
};

const rivals = { player: { member: 'Terry Fuerst', player_id: 5 }, min_games: 5, rivals: [] };

function mockApi(result = { data: career }) {
  api.GET.mockImplementation((path) => {
    if (path === '/data/rivalries/{player}') return Promise.resolve({ data: rivals });
    return Promise.resolve(result);
  });
}

function renderPage(name = 'Terry Fuerst') {
  return render(
    <MemoryRouter initialEntries={[`/career/${encodeURIComponent(name)}`]}>
      <Routes>
        <Route path="/career/:name" element={<CareerPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

test('renders totals, streaks, extremes, the season table, and the profile link', async () => {
  mockApi();
  renderPage();
  expect(await screen.findByText('Total quarters')).toBeTruthy();
  expect(screen.getByText('+6856')).toBeTruthy();
  expect(screen.getByText('437')).toBeTruthy();
  expect(screen.getByText('1 🏆')).toBeTruthy();
  expect(screen.getByText('Longest win streak')).toBeTruthy();
  expect(screen.getByText('15')).toBeTruthy();
  expect(screen.getByText('L3')).toBeTruthy();
  expect(screen.getByText('Best game')).toBeTruthy();
  expect(screen.getByText('+320')).toBeTruthy();
  expect(screen.getByText('Worst game')).toBeTruthy();
  expect(screen.getByText('-210')).toBeTruthy();
  // Season table: finish, cumulative, and the title marker.
  expect(screen.getByText('2 of 30')).toBeTruthy();
  expect(screen.getByText('+2900')).toBeTruthy();
  expect(screen.getAllByText(/🏆/).length).toBeGreaterThan(0);
  expect(screen.getByRole('img', { name: 'Net quarters per season' })).toBeTruthy();
  expect(screen.getByText('Back to Terry Fuerst’s profile').closest('a').getAttribute('href')).toBe('/players/5');
  expect(api.GET).toHaveBeenCalledWith('/data/careers/{player}', {
    params: { path: { player: 'Terry Fuerst' } },
  });
});

test('archive-only players render without a profile link', async () => {
  mockApi({ data: { ...career, member: 'Goldy', player_id: null } });
  renderPage('Goldy');
  expect(await screen.findByText('Total quarters')).toBeTruthy();
  expect(screen.queryByText(/Back to/)).toBeNull();
});

test('shows the error state for an unknown player', async () => {
  mockApi({ error: { status: 404 } });
  renderPage('Nobody');
  expect(await screen.findByText(/No career record for that player/)).toBeTruthy();
});
