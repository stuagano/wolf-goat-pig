import { describe, expect, it, vi } from 'vitest';

import { apiConfig } from '../../config/api.config';
import { apiFetch, readApiError } from '../http';

describe('apiFetch', () => {
  it('sends an authenticated call and an anonymous call through the same error parser', async () => {
    const calls = [];
    vi.stubGlobal('fetch', vi.fn(async (url, init) => {
      calls.push({ url, authorization: new Headers(init?.headers).get('Authorization') });
      return new Response(JSON.stringify({ detail: 'Nope' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      });
    }));

    const anonymous = await apiFetch('/players/8/public-profile');
    const signedIn = await apiFetch('/players/member-contacts', { token: 'abc' });

    expect(calls.map((call) => call.url)).toEqual([
      `${apiConfig.baseUrl}/players/8/public-profile`,
      `${apiConfig.baseUrl}/players/member-contacts`,
    ]);
    expect(calls.map((call) => call.authorization)).toEqual([null, 'Bearer abc']);
    expect((await readApiError(anonymous, 'Player not found')).message).toBe('Nope');
    expect((await readApiError(signedIn, 'Sign in required')).message).toBe('Nope');

    vi.unstubAllGlobals();
  });
});
