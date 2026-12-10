/**
 * One fetch path for signed-in and anonymous calls.
 *
 * The URL comes from `apiConfig.baseUrl`. A token, when the caller is signed
 * in, is the only thing that adds `Authorization`. Error bodies are read by
 * `readApiError` either way.
 */

import { apiConfig } from '../config/api.config';

export function apiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const base = apiConfig.baseUrl.replace(/\/$/, '');
  return `${base}${path.startsWith('/') ? path : `/${path}`}`;
}

type ApiFetchInit = RequestInit & { token?: string | null };

export async function apiFetch(path: string, options: ApiFetchInit = {}): Promise<Response> {
  const { token, headers, ...rest } = options;
  const merged: Record<string, string> = {};
  if (headers instanceof Headers) {
    headers.forEach((value, key) => {
      merged[key] = value;
    });
  } else if (Array.isArray(headers)) {
    headers.forEach(([key, value]) => {
      merged[key] = value;
    });
  } else if (headers) {
    Object.assign(merged, headers);
  }
  if (token) merged.Authorization = `Bearer ${token}`;
  // Keep the exact call shape a raw `fetch` would have had: no second
  // argument when there are no options, and no `headers` key when empty.
  const init: RequestInit = { ...rest };
  if (Object.keys(merged).length > 0) init.headers = merged;
  if (Object.keys(init).length === 0) return fetch(apiUrl(path));
  return fetch(apiUrl(path), init);
}

/**
 * FastAPI `{ detail }` or `{ message }`, the same way for every caller.
 * An array `detail` (validation errors) becomes the joined `msg` fields.
 * A body that is not JSON keeps the caller's fallback plus the status.
 */
export async function readApiError(
  response: Response,
  fallback: string,
): Promise<{ message: string; details: Record<string, unknown> }> {
  try {
    const body: unknown = await response.json();
    const record = body && typeof body === 'object' ? (body as Record<string, unknown>) : {};
    const detail = record.detail;
    const messageField = record.message;
    if (typeof detail === 'string' && detail) return { message: detail, details: record };
    if (Array.isArray(detail)) {
      const message = detail
        .map((entry) => {
          if (entry && typeof entry === 'object' && 'msg' in entry) {
            const msg = (entry as { msg?: unknown }).msg;
            return typeof msg === 'string' && msg ? msg : JSON.stringify(entry);
          }
          return JSON.stringify(entry);
        })
        .join(', ');
      return { message: message || fallback, details: record };
    }
    if (typeof messageField === 'string' && messageField) return { message: messageField, details: record };
    return { message: fallback, details: record };
  } catch {
    return {
      message: `${fallback}: ${response.status} ${response.statusText}`,
      details: {},
    };
  }
}

/**
 * Extract a human-readable message from a FastAPI error body.
 *
 * FastAPI errors come back as `{ detail: string | ValidationError[] }`; this
 * returns the string form and `undefined` for the array/500 cases so callers
 * can fall back to their own message.
 */
export function errorDetail(error: unknown): string | undefined {
  if (error && typeof error === 'object' && 'detail' in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === 'string') return detail;
  }
  return undefined;
}
