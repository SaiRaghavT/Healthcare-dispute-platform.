export class ApiError extends Error {
  status: number;
  details: unknown;

  constructor(status: number, message: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.details = details;
  }
}

import { authHttpEffect } from "../../auth/authState";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export function getApiBaseUrlLabel(): string {
  return API_BASE_URL || "Local Dev Proxy";
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${name}=`;
  const item = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith(prefix));
  return item ? decodeURIComponent(item.slice(prefix.length)) : null;
}

function formatFastApiError(payload: unknown, fallbackStatusText: string): string {
  if (!payload || typeof payload !== "object") {
    return fallbackStatusText || "Request could not be completed.";
  }

  const record = payload as Record<string, unknown>;
  const detail = record.detail;

  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }

  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((entry) => {
        if (entry && typeof entry === "object") {
          const item = entry as Record<string, unknown>;
          const loc = Array.isArray(item.loc)
            ? item.loc.filter((part) => part !== "body").join(".")
            : "field";
          const msg = typeof item.msg === "string" ? item.msg : JSON.stringify(item);
          return `${loc || "input"}: ${msg}`;
        }
        return String(entry);
      })
      .join(" | ");
  }

  if (typeof record.message === "string" && record.message.trim()) {
    return record.message;
  }

  return fallbackStatusText || "Request could not be completed.";
}

async function fetchJson<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const url = `${API_BASE_URL}${path}`;
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const method = (options.method ?? "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    const isLoginEndpoint = path.includes("/auth/login");
    const csrfToken = isLoginEndpoint
      ? readCookie("preidr_login_csrf")
      : (readCookie("preidr_csrf") ?? readCookie("preidr_login_csrf"));
    if (csrfToken && !headers.has("X-CSRF-Token")) headers.set("X-CSRF-Token", csrfToken);
  }

  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      headers,
      credentials: options.credentials ?? "include",
    });
  } catch (err) {
    const message =
      err instanceof Error
        ? `Unable to reach the backend service (${err.message}).`
        : "Unable to reach the backend service.";
    throw new ApiError(0, message);
  }

  const rawText = await response.text();
  let parsedBody: unknown = null;
  if (rawText) {
    try {
      parsedBody = JSON.parse(rawText);
    } catch {
      parsedBody = { detail: rawText };
    }
  }

  if (!response.ok) {
    throw new ApiError(
      response.status,
      formatFastApiError(parsedBody, `${response.status} ${response.statusText}`),
      parsedBody
    );
  }

  return parsedBody as T;
}

export async function requestJson<T>(path: string, options: RequestInit = {}): Promise<T> {
  try {
    return await fetchJson<T>(path, options);
  } catch (error) {
    const isAuthRoute = path.startsWith("/api/v1/auth/");
    if (!(error instanceof ApiError) || error.status !== 401 || isAuthRoute) throw error;
    try {
      await fetchJson("/api/v1/auth/refresh", { method: "POST" });
    } catch {
      if (typeof window !== "undefined" && authHttpEffect(401) === "session-expired") {
        window.dispatchEvent(new Event("preidr:session-expired"));
      }
      throw error;
    }
    return fetchJson<T>(path, options);
  }
}

