import { test, expect } from '@playwright/test';

/**
 * Short production-quality read-after-write for the verify gate.
 * Creates a game, writes hole scores, reads them back via API, and confirms
 * the built frontend still loads.
 */
const API = process.env.VERIFY_API_BASE || 'http://127.0.0.1:8333';
const AUTH = { Authorization: 'Bearer verify-token' };

test.describe('verify read-after-write', () => {
  test('create game, write score, read it back, frontend loads', async ({
    request,
    page,
  }) => {
    const ready = await request.get(`${API}/ready`);
    expect(ready.ok()).toBeTruthy();

    const created = await request.post(`${API}/games/create-custom`, {
      headers: AUTH,
      data: {
        players: Array.from({ length: 4 }, (_, i) => ({
          name: `Verify Player ${i + 1}`,
          handicap: 18,
          // Must match the fixed development Bearer identity (auth_service).
          ...(i === 0 ? { user_id: 'auth0|123456789' } : {}),
        })),
      },
    });
    expect(created.ok(), await created.text()).toBeTruthy();
    const game = await created.json();
    expect(game.game_id).toBeTruthy();
    expect(game.players).toHaveLength(4);

    const gameId = game.game_id;
    const ids = game.players.map((p) => p.id);
    const quarters = Object.fromEntries(ids.map((id, i) => [id, i < 2 ? 1 : -1]));

    const write = await request.post(`${API}/games/${gameId}/scores`, {
      headers: AUTH,
      data: { holes: [{ hole_number: 1, quarters }], current_hole: 2 },
    });
    expect(write.ok(), `write failed: ${write.status()} ${await write.text()}`).toBeTruthy();

    const read = await request.get(`${API}/games/${gameId}/state`, { headers: AUTH });
    expect(read.ok(), await read.text()).toBeTruthy();
    const state = await read.json();
    const history = state?.hole_history || state?.state?.hole_history || [];
    expect(Array.isArray(history), `no hole_history in ${JSON.stringify(state).slice(0, 400)}`).toBeTruthy();
    const hole1 = history.find((h) => (h.hole ?? h.hole_number) === 1);
    expect(hole1, `hole 1 missing after write; history=${JSON.stringify(history).slice(0, 400)}`).toBeTruthy();
    const persisted = hole1.points_delta || hole1.quarters;
    expect(persisted, `hole 1 missing quarters; hole=${JSON.stringify(hole1).slice(0, 400)}`).toBeTruthy();
    for (const [playerId, expected] of Object.entries(quarters)) {
      expect(Number(persisted[playerId]), `points_delta[${playerId}]`).toBe(expected);
    }
    const currentHole = state?.current_hole ?? state?.state?.current_hole;
    expect(currentHole, `current_hole missing in ${JSON.stringify(state).slice(0, 400)}`).toBe(2);

    await page.goto('/');
    await page.waitForLoadState('networkidle');
    // Built SPA must mount — Auth0 placeholders are baked at build time.
    await expect(page.locator('#root')).not.toBeEmpty({ timeout: 15_000 });
    const body = await page.textContent('body');
    expect(body && body.length).toBeGreaterThan(0);
    expect(body).not.toMatch(/Something went wrong|VITE_AUTH0/i);
    expect(body).toMatch(/wolf|goat|pig|golf|score|play|login|home/i);
    // Default development identity is not admin, so DELETE is best-effort.
    // The backend uses a disposable sqlite file created by scripts/verify-e2e.
  });
});
