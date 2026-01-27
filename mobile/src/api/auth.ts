/**
 * Authentication API endpoints
 */

import {apiClient} from './client';
import {setTokens, clearTokens, Tokens} from './storage';

export interface User {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
}

export interface LoginCredentials {
  email: string;
  password: string;
}

export interface RegisterData {
  email: string;
  password: string;
  password_confirm: string;
  first_name?: string;
  last_name?: string;
}

interface TokenResponse {
  access: string;
  refresh: string;
}

export async function login(credentials: LoginCredentials): Promise<User> {
  const response = await apiClient.post<TokenResponse>(
    '/auth/login/',
    credentials,
  );

  const tokens: Tokens = {
    access: response.data.access,
    refresh: response.data.refresh,
  };
  await setTokens(tokens);

  // Fetch and return user details
  return getCurrentUser();
}

export async function register(data: RegisterData): Promise<User> {
  const response = await apiClient.post<TokenResponse & {user: User}>(
    '/auth/register/',
    data,
  );

  const tokens: Tokens = {
    access: response.data.access,
    refresh: response.data.refresh,
  };
  await setTokens(tokens);

  return response.data.user;
}

export async function getCurrentUser(): Promise<User> {
  const response = await apiClient.get<User>('/auth/user/');
  return response.data;
}

export async function logout(): Promise<void> {
  await clearTokens();
}
