import React from 'react';
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import RoundStoryPage from '../RoundStoryPage';

vi.mock('../../hooks/useAuthenticatedFetch', () => ({ useAuthenticatedFetch: () => fetch }));
vi.mock('@auth0/auth0-react', () => ({ useAuth0: vi.fn() }));
import { useAuth0 as mockUseAuth0 } from '@auth0/auth0-react';

beforeEach(() => {
  mockUseAuth0.mockReturnValue({
    isAuthenticated: false,
    loginWithRedirect: vi.fn(),
    getAccessTokenSilently: vi.fn(),
  });
});

const GAME_ID = '4a7f1c20-5d9e-4a1b-8c33-0f9c2d6b7e81';
function renderAlias(result) {
  fetch.mockResolvedValue({ ok: true, json: async () => result });
  return render(<MemoryRouter initialEntries={['/rounds/2026-10-25/A?location=Wing%20Point']}><Routes>
    <Route path="/rounds/:date/:group" element={<RoundStoryPage />} />
    <Route path="/game/:gameId" element={<div>scorecard for {GAME_ID}</div>} />
  </Routes></MemoryRouter>);
}
describe('old scorecard alias navigation', () => {
  test('resolved aliases navigate directly to the existing UUID page', async () => {
    renderAlias({ status: 'resolved', game_ids: [GAME_ID] });
    expect(await screen.findByText(`scorecard for ${GAME_ID}`)).toBeVisible();
    const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
    expect(url.pathname).toBe('/round-reconciliation/aliases');
    expect(Object.fromEntries(url.searchParams)).toEqual({ date: '2026-10-25', group: 'A', location: 'Wing Point' });
  });
  test('missing aliases remain honest and never render sheet-only scores or guessed links', async () => {
    fetch.mockImplementation(async url => {
      if (String(url).includes('/aliases?')) return { ok: true, json: async () => ({ status: 'missing', game_ids: [] }) };
      return { ok: false, status: 404, json: async () => ({ detail: 'Round not found' }) };
    });
    render(<MemoryRouter initialEntries={['/rounds/2026-10-25/A?location=Wing%20Point']}><Routes>
      <Route path="/rounds/:date/:group" element={<RoundStoryPage />} />
    </Routes></MemoryRouter>);
    expect(await screen.findByRole('alert')).toHaveTextContent('Round not found');
    expect(document.querySelector('a[href^="/game/"]')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Post comment' })).toBeNull();
  });

  test('a sheet foursome with no game id opens from its date, group, and course', async () => {
    fetch.mockImplementation(async url => {
      const path = String(url);
      if (path.includes('/aliases?')) return { ok: true, json: async () => ({ status: 'missing', game_ids: [] }) };
      return { ok: true, json: async () => ({
        date: '15-Oct',
        date_sortable: '2026-10-15',
        location: 'Wing Point',
        group: 'B',
        game_id: null,
        players: [
          { member: 'Mark Richardson', quarters: 124, player_id: 47 },
          { member: 'Terry Fuerst', quarters: 44, player_id: 10 },
          { member: 'Hart Williams', quarters: -100, player_id: 39 },
          { member: 'Doug McCombs', quarters: -68, player_id: 22 },
        ],
        comments: [{ id: 3, author_name: 'Jeff', body: 'Hart paid the group.', reactions: [] }],
        reactions: [{ emoji: '🔥', count: 2, reactor_names: ['Mark', 'Terry'], mine: false }],
      }) };
    });
    render(<MemoryRouter initialEntries={['/rounds/2026-10-15/B?location=Wing%20Point']}><Routes>
      <Route path="/rounds/:date/:group" element={<RoundStoryPage />} />
      <Route path="/players/:playerId" element={<div>profile</div>} />
    </Routes></MemoryRouter>);
    expect(await screen.findByRole('heading', { name: '15-Oct 2026' })).toBeVisible();
    expect(screen.getByText('Group B at Wing Point')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Mark Richardson' })).toHaveAttribute('href', '/players/47');
    expect(screen.getByText('+124')).toBeVisible();
    expect(screen.getByText('Terry Fuerst')).toBeVisible();
    expect(screen.getByText('+44')).toBeVisible();
    expect(screen.getByText('Hart Williams')).toBeVisible();
    expect(screen.getByText('-100')).toBeVisible();
    expect(screen.getByText('Doug McCombs')).toBeVisible();
    expect(screen.getByText('-68')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Back to the leaderboard' })).toHaveAttribute('href', '/leaderboard');
    expect(await screen.findByText('Hart paid the group.')).toBeVisible();
    expect(await screen.findByRole('button', { name: '🔥 2' })).toBeVisible();
    expect(document.querySelector('.wgp-clubhouse')).not.toBeNull();
    const storyCall = fetch.mock.calls.map(([url]) => String(url)).find(url => url.includes('/data/rounds/'));
    const storyUrl = new URL(storyCall, 'http://localhost');
    expect(storyUrl.pathname).toBe('/data/rounds/2026-10-15/B');
    expect(storyUrl.searchParams.get('location')).toBe('Wing Point');
    expect(document.querySelector('a[href^="/game/"]')).toBeNull();
  });

  test('the foursome request is not waiting on the alias lookup', async () => {
    let releaseAlias;
    const aliasGate = new Promise((resolve) => { releaseAlias = resolve; });
    fetch.mockImplementation(async (url) => {
      if (String(url).includes('/aliases?')) {
        await aliasGate;
        return { ok: true, json: async () => ({ status: 'missing', game_ids: [] }) };
      }
      return { ok: true, json: async () => ({
        date: '15-Oct', date_sortable: '2026-10-15', location: 'Wing Point', group: 'B', game_id: null,
        players: [{ member: 'Mark Richardson', quarters: 0, player_id: 47 }],
        comments: [], reactions: [],
      }) };
    });
    render(<MemoryRouter initialEntries={['/rounds/2026-10-15/B?location=Wing%20Point']}><Routes>
      <Route path="/rounds/:date/:group" element={<RoundStoryPage />} />
    </Routes></MemoryRouter>);
    await screen.findByText('Loading round…');
    const called = () => fetch.mock.calls.map(([url]) => String(url));
    await vi.waitFor(() => expect(called().some((url) => url.includes('/data/rounds/'))).toBe(true));
    expect(called().some((url) => url.includes('/aliases?'))).toBe(true);
    releaseAlias();
    expect(await screen.findByText('0')).toBeVisible();
  });
});

const sheetStory = {
  date: '15-Oct',
  date_sortable: '2026-10-15',
  location: 'Wing Point',
  group: 'B',
  game_id: null,
  players: [
    { member: 'Mark Richardson', quarters: 124, player_id: 47 },
    { member: 'Terry Fuerst', quarters: 44, player_id: 10 },
    { member: 'Hart Williams', quarters: -100, player_id: 39 },
    { member: 'Doug McCombs', quarters: -68, player_id: 22 },
  ],
  comments: [],
  reactions: [{ emoji: '🔥', count: 2, reactor_names: ['Mark', 'Terry'], mine: false }],
};

function mockSheetFetch(storyOverrides = {}) {
  const story = { ...sheetStory, ...storyOverrides };
  fetch.mockImplementation(async (url, options) => {
    const path = String(url);
    if (options?.method === 'POST') {
      const pathname = new URL(path, 'http://localhost').pathname;
      if (pathname.endsWith('/reactions')) {
        return { ok: true, json: async () => [{ ...story.reactions[0], count: 3, mine: true }] };
      }
      return { ok: true, json: async () => ({ id: 11, author_name: 'Stuart', author_profile_id: 2, body: JSON.parse(options.body).body, created_at: '2026-10-15T20:00:00', can_delete: true, reactions: [] }) };
    }
    if (path.includes('/aliases?')) return { ok: true, json: async () => ({ status: 'missing', game_ids: [] }) };
    if (path.endsWith('/players/me')) return { ok: true, json: async () => ({ id: 2 }) };
    return { ok: true, json: async () => story };
  });
}

function renderSheetStory() {
  return render(<MemoryRouter initialEntries={['/rounds/2026-10-15/B?location=Wing%20Point']}><Routes>
    <Route path="/rounds/:date/:group" element={<RoundStoryPage />} />
  </Routes></MemoryRouter>);
}

describe('round detail page without a saved game', () => {
  test('ranks players by quarters with win and loss styling inside clubhouse sections', async () => {
    mockSheetFetch();
    renderSheetStory();
    await screen.findByRole('heading', { name: '15-Oct 2026' });
    const section = document.querySelector('.wgp-round-story__players').closest('.wgp-clubhouse__section');
    expect(section).not.toBeNull();
    const rows = [...document.querySelectorAll('.wgp-round-story__player')];
    expect(rows.map(row => row.querySelector('.wgp-round-story__name').textContent))
      .toEqual(['Mark Richardson', 'Terry Fuerst', 'Doug McCombs', 'Hart Williams']);
    const quarters = rows.map(row => row.querySelector('.wgp-round-story__quarters'));
    expect(quarters[0].textContent).toBe('+124');
    expect(quarters[0].className).toContain('wgp-round-story__quarters--win');
    expect(quarters[1].className).toContain('wgp-round-story__quarters--win');
    expect(quarters[2].textContent).toBe('-68');
    expect(quarters[2].className).toContain('wgp-round-story__quarters--loss');
    expect(quarters[3].className).toContain('wgp-round-story__quarters--loss');
  });

  test('shows the empty state and a sign-in prompt when signed out', async () => {
    mockSheetFetch();
    renderSheetStory();
    expect(await screen.findByText('No comments yet.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Sign in to comment' })).toBeVisible();
    expect(screen.queryByLabelText('Add a comment')).toBeNull();
    expect(screen.getByRole('button', { name: '🔥 2' })).toBeVisible();
  });

  test('posts a comment to the date/group endpoint with the location', async () => {
    mockUseAuth0.mockReturnValue({ isAuthenticated: true, loginWithRedirect: vi.fn(), getAccessTokenSilently: vi.fn().mockResolvedValue('test-token') });
    mockSheetFetch();
    renderSheetStory();
    fireEvent.change(await screen.findByLabelText('Add a comment'), { target: { value: 'Great round!' } });
    fireEvent.click(screen.getByRole('button', { name: 'Post comment' }));
    expect(await screen.findByText('Great round!', { selector: 'p' })).toBeInTheDocument();
    const postCall = fetch.mock.calls.find(([, options]) => options?.method === 'POST');
    const postUrl = new URL(postCall[0], 'http://localhost');
    expect(postUrl.pathname).toBe('/data/rounds/2026-10-15/B/comments');
    expect(postUrl.searchParams.get('location')).toBe('Wing Point');
    expect(screen.getByLabelText('Add a comment')).toHaveValue('');
  });

  test('toggles a round reaction on the date/group endpoint with the location', async () => {
    mockUseAuth0.mockReturnValue({ isAuthenticated: true, loginWithRedirect: vi.fn(), getAccessTokenSilently: vi.fn().mockResolvedValue('test-token') });
    mockSheetFetch();
    renderSheetStory();
    fireEvent.click(await screen.findByRole('button', { name: '🔥 2' }));
    expect(await screen.findByRole('button', { name: '🔥 3' })).toHaveAttribute('aria-pressed', 'true');
    const postCall = fetch.mock.calls.find(([, options]) => options?.method === 'POST');
    const postUrl = new URL(postCall[0], 'http://localhost');
    expect(postUrl.pathname).toBe('/data/rounds/2026-10-15/B/reactions');
    expect(postUrl.searchParams.get('location')).toBe('Wing Point');
  });
});
