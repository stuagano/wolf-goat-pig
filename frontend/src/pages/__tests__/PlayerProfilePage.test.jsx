import React from 'react';
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import PlayerProfilePage from '../PlayerProfilePage';
import { useAuth0 as mockUseAuth0 } from '@auth0/auth0-react';

vi.mock('@auth0/auth0-react', () => ({
  useAuth0: vi.fn(),
}));

const mockUsePlayerProfile = vi.fn();
vi.mock('../../hooks/usePlayerProfile', () => ({
  usePlayerProfile: () => mockUsePlayerProfile(),
}));

const baseProfile = {
  id: 21,
  name: 'Kevin Gent',
  handicap: 7.6,
  description: null,
  avatar_url: null,
  has_avatar_image: false,
  last_played: null,
  created_at: '2025-10-14T17:52:37.182507',
  available_days: [],
  game_history: [
    { date: '2026-06-13', location: 'Wingpoint', score: 4, duration: '02:15:00', source: 'primary_sheet' },
    { date: '2026-06-06', location: 'Wingpoint', score: -2, duration: null, source: 'member' },
  ],
  badges: [],
  total_badges: 33,
  stats: { games_played: 2, games_won: 1, total_earnings: 200, solo_wins: 0 },
};

const renderPage = (playerId = '21') =>
  render(
    <MemoryRouter initialEntries={[`/players/${playerId}`]}>
      <Routes>
        <Route path="/players/:playerId" element={<PlayerProfilePage />} />
      </Routes>
    </MemoryRouter>,
  );

beforeEach(() => {
  mockUseAuth0.mockReturnValue({
    getAccessTokenSilently: vi.fn().mockResolvedValue('mock-token'),
    loginWithRedirect: vi.fn(),
  });
  global.fetch = vi.fn(async (url) => {
    if (String(url).includes('/public-profile')) {
      return { ok: true, json: async () => baseProfile };
    }
    if (String(url).includes('/livsow/team-map')) {
      return { ok: true, json: async () => ({}) };
    }
    if (String(url).includes('/players/me/avatar')) {
      return { ok: true, json: async () => ({ has_avatar_image: true }) };
    }
    return { ok: true, json: async () => ({}) };
  });
});

describe('PlayerProfilePage game history', () => {
  test('does not fetch or display LivSow teams while disabled', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    renderPage();

    expect(await screen.findByText(/Game History/)).toBeInTheDocument();
    expect(global.fetch.mock.calls.some(([url]) => String(url).includes('/livsow/'))).toBe(false);
    expect(document.querySelector('.wgp-profile__livsow-pill')).toBeNull();
  });

  test('shows the latest game month and does not show member since', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async () => ({
      ok: true,
      json: async () => ({ ...baseProfile, last_played: '2026-12-02' }),
    }));
    renderPage();

    expect(await screen.findByText('Dec 2026')).toBeInTheDocument();
    expect(screen.getByText(/Last played/)).toBeInTheDocument();
    expect(screen.queryByText(/Member since/)).toBeNull();
    expect(screen.queryByText(/Oct 2025/)).toBeNull();
  });

  test('renders recorded rounds with date, location, and signed score', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } }); // viewing someone else
    renderPage();

    expect(await screen.findByText(/Game History/)).toBeInTheDocument();
    expect(screen.getAllByText(/Wingpoint/)).toHaveLength(2);
    expect(screen.getByText('+4')).toBeInTheDocument();
    expect(screen.getByText('-2')).toBeInTheDocument();
  });

  test('shows the season card and a champion badge without changing the current-season scoreboard', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        ...baseProfile,
        season_lines: [
          { season: '2025-2026', rounds: 4, quarters: 100, average: 25, best: 80, worst: -10, finish: 1, field_size: 12, current: false, tied: false },
          { season: '2026-2027', rounds: 2, quarters: 2, average: 1, best: 4, worst: -2, finish: 8, field_size: 20, current: true, tied: false },
          { season: 'Career', rounds: 6, quarters: 102, average: 17, best: 80, worst: -10, finish: null, current: false, tied: false },
        ],
        championships: ['2025-2026'],
      }),
    }));
    renderPage();

    expect(await screen.findByText('Current season')).toBeInTheDocument();
    expect(screen.getByText('Season by season')).toBeInTheDocument();
    expect(screen.getByText('2025-26')).toBeInTheDocument();
    expect(screen.getByText('2026-27 · current')).toBeInTheDocument();
    expect(screen.getByText('Career')).toBeInTheDocument();
    expect(screen.getByText('1 of 12')).toBeInTheDocument();
    expect(screen.getByText('Champion: 2025-26')).toBeInTheDocument();
    expect(screen.getByLabelText('2025-26 Champion')).toBeInTheDocument();
  });

  test('scoreboard totals quarters from the full round history, not in-app wins', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    renderPage();

    expect(await screen.findByText('Current season')).toBeInTheDocument();
    expect(screen.getByText('Quarters')).toBeInTheDocument();
    expect(screen.getByText('Avg Quarters (scored)')).toBeInTheDocument();
    expect(screen.queryByText('Wins')).toBeNull();
    expect(screen.queryByText(/\(shown\)/)).toBeNull();

    const scoreboard = [...document.querySelectorAll('.wgp-profile__stat')].map(el => el.textContent);
    expect(scoreboard).toEqual([
      '2Known appearances',
      '2Scored rounds',
      '0Incomplete / provisional',
      '+2Quarters',
      '+1Avg Quarters (scored)',
    ]);
  });

  test('rounds the scored average and keeps the exact quarters total', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        ...baseProfile,
        history_summary: {
          known_appearances: 23,
          scored_rounds: 23,
          incomplete_rounds: 0,
          total_quarters: 397,
          avg_quarters: 397 / 23,
          rounds_with_hole_detail: 0,
        },
        game_history: [],
      }),
    }));
    renderPage();

    expect(await screen.findByText('Quarters')).toBeInTheDocument();
    const scoreboard = [...document.querySelectorAll('.wgp-profile__stat')].map(el => el.textContent);
    expect(scoreboard).toEqual([
      '23Known appearances',
      '23Scored rounds',
      '0Incomplete / provisional',
      '+397Quarters',
      '+17Avg Quarters (scored)',
    ]);
  });

  test('keeps incomplete participation outside scored totals and preserves fractions', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async () => ({ ok: true, json: async () => ({
      ...baseProfile,
      game_history: [
        { game_id: 'g1', participant_id: 'one', date: '2026-06-13', score: 2.5, score_eligible: true },
        { game_id: 'g2', participant_id: 'two', date: '2026-06-06', score: null, score_eligible: false },
        { game_id: 'g3', participant_id: 'three', date: '2026-06-05', score: 99, score_eligible: false },
      ],
    }) }));
    renderPage();

    expect(await screen.findByText('Scored rounds')).toBeInTheDocument();
    const scoreboard = [...document.querySelectorAll('.wgp-profile__stat')].map(el => el.textContent);
    expect(scoreboard).toEqual([
      '3Known appearances', '1Scored rounds',
      '2Incomplete / provisional', '+2.5Quarters', '+3Avg Quarters (scored)',
    ]);
    expect(screen.getByText('Not recorded')).toBeInTheDocument();
  });

  test('shows empty state when no rounds recorded', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async (url) => {
      if (String(url).includes('/public-profile')) {
        return { ok: true, json: async () => ({ ...baseProfile, game_history: [] }) };
      }
      return { ok: true, json: async () => ({}) };
    });
    renderPage();

    expect(await screen.findByText(/No recorded rounds yet/)).toBeInTheDocument();
  });

  test('a round with hole-by-hole data expands to show it on click; the nudge appears for the rest', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async (url) => {
      if (String(url).includes('/public-profile')) {
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            game_history: [
              {
                date: '2026-06-13', location: 'Wingpoint', score: 4, source: 'database',
                holes: [{ hole: 1, quarters: 2, gross_score: 4 }, { hole: 2, quarters: -1, gross_score: 6 }],
              },
              { date: '2026-06-06', location: 'Wingpoint', score: -2, source: 'primary_sheet', holes: null },
            ],
          }),
        };
      }
      return { ok: true, json: async () => ({}) };
    });
    renderPage();

    expect(await screen.findByText('▾ hole-by-hole')).toBeInTheDocument();
    const holeQuarters = () =>
      [...document.querySelectorAll('.wgp-profile__hole-quarters')].map(el => el.textContent);
    expect(holeQuarters()).toEqual([]); // collapsed by default

    fireEvent.click(screen.getByText('▾ hole-by-hole'));
    expect(holeQuarters()).toEqual(['+2', '-1']);

    expect(screen.getByText(/Score live in the app or scan your scorecard/)).toBeInTheDocument();
    expect(screen.getByText(/1 of 2 rounds already have it/)).toBeInTheDocument();
  });

  test('scoreboard counts every round while the list stays collapsed until Show all', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    const summary = {
      known_appearances: 3,
      scored_rounds: 2,
      incomplete_rounds: 1,
      total_quarters: 6.5,
      avg_quarters: 3.25,
      rounds_with_hole_detail: 1,
    };
    const recent = [
      { date: '2026-06-13', location: 'Wingpoint', score: 4, score_eligible: true, holes: null },
      { date: '2026-06-06', location: 'Wingpoint', score: null, score_eligible: false, holes: null },
    ];
    const older = {
      date: '2026-05-01',
      location: 'Older Course',
      score: 2.5,
      score_eligible: true,
      holes: [{ hole: 1, quarters: 2.5, gross_score: 4 }],
    };
    global.fetch = vi.fn(async (url) => {
      const href = String(url);
      if (href.includes('/public-profile')) {
        const full = href.includes('history_limit=0');
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            history_summary: summary,
            game_history: full ? [...recent, older] : recent,
          }),
        };
      }
      return { ok: true, json: async () => ({}) };
    });
    renderPage();

    expect(await screen.findByText('Known appearances')).toBeInTheDocument();
    const scoreboard = [...document.querySelectorAll('.wgp-profile__stat')].map(el => el.textContent);
    expect(scoreboard).toEqual([
      '3Known appearances', '2Scored rounds',
      '1Incomplete / provisional', '+6.5Quarters', '+3Avg Quarters (scored)',
    ]);
    expect(screen.getByText(/Game History/)).toHaveTextContent('(3)');
    expect(screen.queryByText('Older Course')).toBeNull();
    expect(screen.getByText(/1 of 3 rounds already have it/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
    expect(await screen.findByText('Older Course')).toBeInTheDocument();
    expect(global.fetch.mock.calls.some(([url]) => String(url).includes('history_limit=0'))).toBe(true);
    expect(screen.getByText('+2.5')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Show recent' }));
    expect(screen.queryByText('Older Course')).toBeNull();
    expect(screen.getByText('+6.5')).toBeInTheDocument();
  });

  test('a late show-all response does not replace the next player', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    let releaseFullHistory;
    const fullHistoryGate = new Promise((resolve) => {
      releaseFullHistory = resolve;
    });
    const summary = {
      known_appearances: 2,
      scored_rounds: 1,
      incomplete_rounds: 1,
      total_quarters: 4,
      avg_quarters: 4,
      rounds_with_hole_detail: 0,
    };
    global.fetch = vi.fn(async (url) => {
      const href = String(url);
      if (href.includes('history_limit=0')) {
        await fullHistoryGate;
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            history_summary: summary,
            game_history: [{ date: '2026-05-01', location: 'Stale Course', score: 9 }],
          }),
        };
      }
      if (href.includes('/players/22/public-profile')) {
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            id: 22,
            name: 'Other Golfer',
            history_summary: summary,
            game_history: [{ date: '2026-01-01', location: 'Other Course', score: 4 }],
          }),
        };
      }
      if (href.includes('/public-profile')) {
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            history_summary: summary,
            game_history: [{ date: '2026-06-13', location: 'Wingpoint', score: 4 }],
          }),
        };
      }
      return { ok: true, json: async () => ({}) };
    });

    const OpenOtherProfile = () => {
      const navigate = useNavigate();
      return <button type="button" onClick={() => navigate('/players/22')}>Open other profile</button>;
    };
    render(
      <MemoryRouter initialEntries={['/players/21']}>
        <OpenOtherProfile />
        <Routes>
          <Route path="/players/:playerId" element={<PlayerProfilePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText('Kevin Gent')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open other profile' }));
    expect(await screen.findByText('Other Golfer')).toBeInTheDocument();
    expect(screen.getByText('Other Course')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show all' })).toBeEnabled();

    await act(async () => {
      releaseFullHistory();
      await fullHistoryGate;
    });

    expect(screen.queryByText('Stale Course')).toBeNull();
    expect(screen.getByText('Other Golfer')).toBeInTheDocument();
    expect(screen.getByText('Other Course')).toBeInTheDocument();
    expect(screen.queryByText('Could not load every round')).toBeNull();
  });
});

describe('PlayerProfilePage badges', () => {
  test('renders earned badges with name and rarity', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async (url) => {
      if (String(url).includes('/public-profile')) {
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            badges: [
              { name: 'First Win', description: 'Won your first game', rarity: 'common', category: 'wins', emoji: '🎉' },
              { name: 'Legend', description: 'Legendary feat', rarity: 'legendary', emoji: '👑' },
            ],
          }),
        };
      }
      return { ok: true, json: async () => ({}) };
    });
    renderPage();

    expect(await screen.findByText('First Win')).toBeInTheDocument();
    expect(screen.getByText('Legend')).toBeInTheDocument();
    expect(screen.queryByText(/No badges earned yet/)).toBeNull();
  });

  test('still shows the Badges section with a locked empty-state when a player has none', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    renderPage(); // baseProfile has badges: []

    expect(await screen.findByText(/Badges/)).toBeInTheDocument();
    expect(screen.getByText(/No badges earned yet/)).toBeInTheDocument();
    expect(screen.getAllByText('Locked').length).toBeGreaterThan(0);
  });

  test('clicking a badge on your own profile equips it and does nothing on someone else\'s', async () => {
    const badgeProfile = {
      ...baseProfile,
      badges: [{ id: 42, name: 'First Win', description: 'Won your first game', rarity: 'common', emoji: '🎉', showcased: false }],
    };
    global.fetch = vi.fn(async (url) => {
      if (String(url).includes('/api/badges/me/42/showcase')) {
        return { ok: true, json: async () => ({ showcased: true, position: 1 }) };
      }
      if (String(url).includes('/public-profile')) {
        return { ok: true, json: async () => badgeProfile };
      }
      return { ok: true, json: async () => ({}) };
    });

    // Someone else's profile: clicking the badge must not call the showcase endpoint.
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    const { unmount } = renderPage();
    fireEvent.click(await screen.findByText('First Win'));
    await new Promise(r => setTimeout(r, 0));
    expect(global.fetch.mock.calls.some(([url]) => String(url).includes('/showcase'))).toBe(false);
    unmount();

    // Own profile: clicking equips it.
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 21 } });
    renderPage();
    fireEvent.click(await screen.findByText('First Win'));
    await waitFor(() => {
      expect(global.fetch.mock.calls.some(([url]) => String(url).includes('/api/badges/me/42/showcase'))).toBe(true);
    });
  });
});

describe('PlayerProfilePage handicap display (issue #320)', () => {
  test('shows "Pending" with a GHIN hint when handicap_source is "default"', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async (url) => {
      if (String(url).includes('/public-profile')) {
        return { ok: true, json: async () => ({ ...baseProfile, handicap: 18.0, handicap_source: 'default' }) };
      }
      return { ok: true, json: async () => ({}) };
    });
    renderPage();

    expect(await screen.findByText('Pending')).toBeInTheDocument();
    expect(screen.getByText(/GHIN sync pending/)).toBeInTheDocument();
    // The 18.0 placeholder must NOT be shown as a real handicap.
    expect(screen.queryByText('18')).toBeNull();
    expect(screen.queryByText('18.0')).toBeNull();
  });

  test('shows "Pending" when handicap_source is missing', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    // baseProfile has no handicap_source at all.
    renderPage();

    expect(await screen.findByText('Pending')).toBeInTheDocument();
    expect(screen.getByText(/GHIN sync pending/)).toBeInTheDocument();
  });

  test('shows the GHIN handicap value with a freshness note when source is "ghin"', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    global.fetch = vi.fn(async (url) => {
      if (String(url).includes('/public-profile')) {
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            handicap: 7.6,
            handicap_source: 'ghin',
            ghin_last_updated: '2026-07-01T12:00:00Z',
          }),
        };
      }
      return { ok: true, json: async () => ({}) };
    });
    renderPage();

    expect(await screen.findByText('7.6')).toBeInTheDocument();
    expect(screen.getByText(/GHIN ·/)).toBeInTheDocument();
    expect(screen.queryByText('Pending')).toBeNull();
  });

  test('shows the saved GHIN number and refreshes by that id', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 }, isAdmin: true });
    global.fetch = vi.fn(async (url) => {
      if (String(url).includes('/public-profile')) {
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            handicap: 0.7,
            handicap_source: 'ghin',
            ghin_id: '2370624',
            ghin_last_updated: '2026-12-09T00:31:48Z',
          }),
        };
      }
      if (String(url).includes('/ghin/sync-player-handicap/21')) {
        return { ok: true, status: 200, json: async () => ({ status: 'success' }) };
      }
      return { ok: true, json: async () => ({}) };
    });
    renderPage();

    expect(await screen.findByText('0.7')).toBeInTheDocument();
    expect(screen.getByText('2370624')).toBeInTheDocument();
    expect(screen.getByText(/GHIN ·/)).toBeInTheDocument();
    expect(global.fetch.mock.calls.some(([url]) => String(url).includes('/ghin/lookup'))).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: 'Refresh from GHIN' }));
    await waitFor(() => {
      expect(global.fetch.mock.calls.some(([url, opts]) => (
        String(url).includes('/ghin/sync-player-handicap/21') && opts?.method === 'POST'
      ))).toBe(true);
    });
    expect(global.fetch.mock.calls.some(([url]) => String(url).includes('/ghin/lookup'))).toBe(false);
  });

  test('a refresh that finishes after leaving the page does not replace the new profile', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 }, isAdmin: true });
    let releaseSync;
    const syncGate = new Promise((resolve) => { releaseSync = resolve; });
    global.fetch = vi.fn(async (url) => {
      const path = String(url);
      if (path.includes('/ghin/sync-player-handicap/21')) {
        await syncGate;
        return { ok: true, status: 200, json: async () => ({ status: 'success' }) };
      }
      if (path.includes('/players/22/public-profile')) {
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            id: 22,
            name: 'Other Golfer',
            handicap: 4,
            handicap_source: 'ghin',
            ghin_id: '1111111',
          }),
        };
      }
      if (path.includes('/players/21/public-profile')) {
        return {
          ok: true,
          json: async () => ({
            ...baseProfile,
            id: 21,
            name: 'Kevin Gent',
            handicap: 0.7,
            handicap_source: 'ghin',
            ghin_id: '2370624',
          }),
        };
      }
      return { ok: true, json: async () => ({}) };
    });

    function RoutesWithJump() {
      const navigate = useNavigate();
      return (
        <>
          <button type="button" onClick={() => navigate('/players/22')}>Open player 22</button>
          <Routes>
            <Route path="/players/:playerId" element={<PlayerProfilePage />} />
          </Routes>
        </>
      );
    }
    render(
      <MemoryRouter initialEntries={['/players/21']}>
        <RoutesWithJump />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Kevin Gent')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh from GHIN' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open player 22' }));
    expect(await screen.findByText('Other Golfer')).toBeInTheDocument();

    const profilesBefore = global.fetch.mock.calls.filter(([url]) => String(url).includes('/players/21/public-profile')).length;
    releaseSync();
    await waitFor(() => {
      const profilesAfter = global.fetch.mock.calls.filter(([url]) => String(url).includes('/players/21/public-profile')).length;
      expect(profilesAfter).toBeGreaterThan(profilesBefore);
    });
    expect(screen.getByText('Other Golfer')).toBeInTheDocument();
    expect(screen.queryByText('Kevin Gent')).toBeNull();
  });

  test('shows the sync error from the API', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 }, isAdmin: true });
    global.fetch = vi.fn(async (url) => {
      if (String(url).includes('/public-profile')) {
        return {
          ok: true,
          json: async () => ({ ...baseProfile, handicap: 0.7, handicap_source: 'ghin', ghin_id: '2370624' }),
        };
      }
      if (String(url).includes('/ghin/sync-player-handicap/')) {
        return { ok: false, status: 500, json: async () => ({ detail: 'GHIN API error: 401 - token rejected' }) };
      }
      return { ok: true, json: async () => ({}) };
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Refresh from GHIN' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('GHIN API error: 401 - token rejected');
    expect(global.fetch.mock.calls.some(([url]) => String(url).includes('/ghin/lookup'))).toBe(false);
  });

  test('does not look up a name when the player has no saved GHIN', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 }, isAdmin: true });
    renderPage();

    await screen.findByText('Kevin Gent');
    expect(screen.queryByRole('button', { name: 'Refresh from GHIN' })).toBeNull();
    expect(screen.queryByRole('button', { name: /look up/i })).toBeNull();
    expect(global.fetch.mock.calls.some(([url]) => String(url).includes('/ghin/lookup'))).toBe(false);
  });
});

describe('PlayerProfilePage avatar upload', () => {
  test('does not show an upload control on someone else\'s profile', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 999 } });
    renderPage();

    await screen.findByText('Kevin Gent');
    expect(screen.queryByTitle('Change photo')).toBeNull();
  });

  test('shows upload control on own profile and posts the selected file', async () => {
    mockUsePlayerProfile.mockReturnValue({ profile: { id: 21 } }); // viewing own profile
    renderPage();

    await screen.findByText('Kevin Gent');
    const trigger = screen.getByTitle('Change photo');
    expect(trigger).toBeInTheDocument();

    const file = new File(['fake-bytes'], 'photo.jpg', { type: 'image/jpeg' });
    const input = document.querySelector('input[type="file"]');
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => {
      const avatarCall = global.fetch.mock.calls.find(([url]) => String(url).includes('/players/me/avatar'));
      expect(avatarCall).toBeTruthy();
      expect(avatarCall[1].method).toBe('POST');
      expect(avatarCall[1].body).toBeInstanceOf(FormData);
    });
  });
});
