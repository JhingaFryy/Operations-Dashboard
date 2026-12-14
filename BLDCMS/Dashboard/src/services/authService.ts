import api from '../api/client';
import type { AuthResponse, LoginPayload, UserProfile } from '../types';

export const authService = {
  login: (payload: LoginPayload) => api.post<AuthResponse>('/auth/login', payload),
  me: () => api.get<UserProfile>('/auth/me'),
  // No user_id/employee_id in the payload - the backend identifies the account to change purely
  // from the caller's own access token (see backend/app/api/auth.py's /auth/change-password).
  changePassword: (payload: { current_password: string; new_password: string; confirm_new_password: string }) =>
    api.post<{ message: string }>('/auth/change-password', payload)
};
