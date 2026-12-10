import { apiUrl } from '../api/http';
export { formatQuarters } from '../utils/quarters';

export async function readRoundResponse(response) {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(typeof data.detail === 'string' ? data.detail : `Round request failed (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return data;
}
export const reviewUrl = (path = '') => apiUrl(`/round-reconciliation${path}`);
