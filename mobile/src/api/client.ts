/**
 * Axios API client with JWT interceptor
 */

import axios, {AxiosError, InternalAxiosRequestConfig} from 'axios';
import {getTokens, setTokens, clearTokens, Tokens} from './storage';

// TODO: Move to environment config
const BASE_URL = 'http://localhost:8000/api';

export const apiClient = axios.create({
  baseURL: BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor - attach access token
apiClient.interceptors.request.use(
  async (config: InternalAxiosRequestConfig) => {
    const tokens = await getTokens();
    if (tokens?.access) {
      config.headers.Authorization = `Bearer ${tokens.access}`;
    }
    return config;
  },
  error => Promise.reject(error),
);

// Response interceptor - handle token refresh
apiClient.interceptors.response.use(
  response => response,
  async (error: AxiosError) => {
    const originalRequest = error.config as InternalAxiosRequestConfig & {
      _retry?: boolean;
    };

    // If 401 and we haven't tried refreshing yet
    if (error.response?.status === 401 && !originalRequest._retry) {
      originalRequest._retry = true;

      try {
        const tokens = await getTokens();
        if (tokens?.refresh) {
          // Try to refresh the token
          const response = await axios.post<{access: string}>(
            `${BASE_URL}/auth/token/refresh/`,
            {refresh: tokens.refresh},
          );

          const newTokens: Tokens = {
            access: response.data.access,
            refresh: tokens.refresh,
          };
          await setTokens(newTokens);

          // Retry original request with new token
          originalRequest.headers.Authorization = `Bearer ${newTokens.access}`;
          return apiClient(originalRequest);
        }
      } catch {
        // Refresh failed, clear tokens
        await clearTokens();
      }
    }

    return Promise.reject(error);
  },
);
