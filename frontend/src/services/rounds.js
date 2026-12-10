import { fetchJson } from "./fetchJson";

const roundFetchJson = async (path, getAccessToken, options = {}) => {
  const token = await getAccessToken();
  return fetchJson(path, {
    ...options,
    headers: {
      Authorization: `Bearer ${token}`,
      ...options.headers,
    },
  });
};

export const postMyRound = (getAccessToken, round, requestKey) => roundFetchJson(
  "/players/me/round",
  getAccessToken,
  {
    method: "POST",
    headers: { "Idempotency-Key": requestKey },
    body: JSON.stringify(round),
  },
);

export const fetchMyRounds = (getAccessToken) => roundFetchJson(
  "/players/me/rounds",
  getAccessToken,
);
