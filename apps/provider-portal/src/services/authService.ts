import { requestJson } from "./api/client";
import type { AuthUser } from "../auth/authState";

interface AuthResponse {
  expires_in: number;
  user: AuthUser;
}

export const authService = {
  async login(email: string, password: string): Promise<AuthUser> {
    await requestJson<void>("/api/v1/auth/csrf");
    const result = await requestJson<AuthResponse>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    return result.user;
  },

  async refresh(): Promise<AuthUser> {
    const result = await requestJson<AuthResponse>("/api/v1/auth/refresh", { method: "POST" });
    return result.user;
  },

  logout(): Promise<void> {
    return requestJson<void>("/api/v1/auth/logout", { method: "POST" });
  },
};
