import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import RivalsSection from '../RivalsSection';
import { api } from '../../../api/client';

vi.mock('../../../api/client', () => ({ api: { GET: vi.fn() } }));

const payload = {
  player: { member: 'Steve Sutorius', player_id: 25 },
  min_games: 5,
  rivals: [
    {
      member: 'Allen Avery',
      player_id: 3,
      record: { wins: 95, losses: 53, ties: 0 },
      games_together: 148,
      net_quarters: 9062,
    },
    {
      member: 'Brett Saks',
      player_id: null,
      record: { wins: 46, losses: 54, ties: 2 },
      games_together: 102,
      net_quarters: -1156,
    },
  ],
};

function renderSection() {
  api.GET.mockImplementation(() => Promise.resolve({ data: payload }));
  return render(
    <MemoryRouter>
      <RivalsSection name="Steve Sutorius" />
    </MemoryRouter>,
  );
}

test('renders rivals with records and links to the head-to-head view', async () => {
  renderSection();
  expect(await screen.findByText('Allen Avery')).toBeTruthy();
  expect(screen.getByText('95-53 in 148 games')).toBeTruthy();
  expect(screen.getByText('46-54-2 in 102 games')).toBeTruthy();
  expect(screen.getByText('+9062')).toBeTruthy();
  expect(screen.getByText('-1156')).toBeTruthy();
  expect(screen.getByRole('link', { name: 'Allen Avery' }).getAttribute('href')).toBe(
    '/head-to-head/Steve%20Sutorius/Allen%20Avery',
  );
  expect(api.GET).toHaveBeenCalledWith('/data/rivalries/{player}', {
    params: { path: { player: 'Steve Sutorius' } },
  });
});

test('shows the empty state when there are no rivals', async () => {
  api.GET.mockImplementation(() =>
    Promise.resolve({ data: { player: { member: 'Bill', player_id: null }, min_games: 5, rivals: [] } }),
  );
  render(
    <MemoryRouter>
      <RivalsSection name="Bill" />
    </MemoryRouter>,
  );
  expect(await screen.findByText(/No rivalries yet/)).toBeTruthy();
});

test('shows the error state when the request fails', async () => {
  api.GET.mockImplementation(() => Promise.resolve({ error: { status: 500 } }));
  render(
    <MemoryRouter>
      <RivalsSection name="Bill" />
    </MemoryRouter>,
  );
  expect(await screen.findByText(/Could not load rivals/)).toBeTruthy();
});
