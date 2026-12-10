import { useCallback } from "react";
import { useAuth0 } from "@auth0/auth0-react";

import { apiFetch } from "../api/http";
import { acquireAccessToken, apiTokenOptions } from "../services/authToken";

export const useAuthenticatedFetch = () => {
  const { getAccessTokenSilently } = useAuth0();

  return useCallback(
    async (url, options = {}) => {
      const token = await acquireAccessToken(getAccessTokenSilently, apiTokenOptions);
      return apiFetch(url, { ...options, token });
    },
    [getAccessTokenSilently],
  );
};

export default useAuthenticatedFetch;
