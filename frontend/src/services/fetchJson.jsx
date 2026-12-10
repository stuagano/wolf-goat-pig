/**
 * Fetch wrapper with standard error handling for JSON APIs
 *
 * Routes through the shared client (`apiFetch`); the error text stays the
 * `HTTP <status>: <statusText>` / `detail` format callers already handle.
 *
 * @param {string} url - The URL to fetch (absolute, or a path under the API base URL)
 * @param {Object} options - Fetch options (method, headers, body, etc.)
 * @returns {Promise<any>} - Parsed JSON response
 * @throws {Error} - On HTTP errors or invalid JSON
 */
import { apiFetch } from "../api/http";

export const fetchJson = async (url, options = {}) => {
  const response = await apiFetch(url, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...options.headers,
    },
  });

  if (!response.ok) {
    // Try to get error detail from response body
    let errorMessage = `HTTP ${response.status}: ${response.statusText}`;
    try {
      const errorData = await response.json();
      if (errorData.detail) {
        errorMessage = errorData.detail;
      }
    } catch {
      // Ignore JSON parse errors for error response
    }
    const error = new Error(errorMessage);
    error.status = response.status;
    throw error;
  }

  const data = await response.json();
  return data;
};

export default fetchJson;
