import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AllTime from '../AllTime';
import { api } from '../../../../api/client';

vi.mock('../../../../api/client', () => ({ api: { GET: vi.fn() } }));

const payload = {
  min_games: 10,
  hidden_count: 1,
  current_season: '2026-2027',
  seasons_covered: ['2025-2026', '2026-2027'],
  players: [
    {
      rank: 1,
      member: 'Steve Sutorius',
      player_id: 25,
      total_quarters: 7592,
      games_played: 399,
      average_per_game: 19.03,
      seasons_played: 6,
      titles: ['2025-2026'],
      best_season: { season: '2025-2026', quarters: 3510 },
    },
    {
      rank: 2,
      member: 'Terry Fuerst',
      player_id: null,
      total_quarters: 6928,
      games_played: 437,
      average_per_game: 15.85,
      seasons_played: 9,
      titles: [],
      best_season: { season: '2018-2019', quarters: 1452 },
    },
  ],
};

function renderAllTime() {
  api.GET.mockImplementation(() => Promise.resolve({ data: payload }));
  return render(
    <MemoryRouter>
      <AllTime />
    </MemoryRouter>
  );
}

test('renders the all-time rows with profile links and formatted quarters', async () => {
  renderAllTime();
  expect(await screen.findByText('Steve Sutorius')).toBeTruthy();
  expect(screen.getByText('+7592')).toBeTruthy();
  expect(screen.getByText('+19')).toBeTruthy();
  expect(screen.getByText('437')).toBeTruthy();
  expect(screen.getByText('1 🏆 (2025-2026)')).toBeTruthy();
  expect(screen.getByText('2018-2019 (+1452)')).toBeTruthy();
  expect(screen.getByRole('link', { name: 'Steve Sutorius' }).getAttribute('href')).toBe('/players/25');
  // Archive-only players have no profile; their rows open the name-keyed career page.
  expect(screen.getByRole('link', { name: 'Terry Fuerst' }).getAttribute('href')).toBe('/career/Terry%20Fuerst');
  expect(api.GET).toHaveBeenCalledWith('/data/leaderboard/all-time', { params: { query: { min_games: 10 } } });
});

test('show-all refetches with min_games 0 and sorting toggles direction', async () => {
  renderAllTime();
  fireEvent.click(await screen.findByRole('button', { name: 'Show all (1 more)' }));
  await waitFor(() => {
    expect(api.GET).toHaveBeenCalledWith('/data/leaderboard/all-time', { params: { query: { min_games: 0 } } });
  });
  fireEvent.click(screen.getByRole('button', { name: 'Sort by Games' }));
  const rows = screen.getAllByRole('row');
  expect(rows[1].textContent).toContain('Terry Fuerst');
});

test('shows an error state when the fetch fails', async () => {
  api.GET.mockImplementation(() => Promise.resolve({ error: { status: 500 } }));
  render(
    <MemoryRouter>
      <AllTime />
    </MemoryRouter>
  );
  expect(await screen.findByText(/Could not load the all-time leaderboard/)).toBeTruthy();
});
