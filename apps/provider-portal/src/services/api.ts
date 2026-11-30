export class ApiError extends Error {
  readonly status: number;

  readonly code?: string;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function readCookie(name: string) {
  const prefix = `${name}=`;
  const cookie = document.cookie.split(';').map(value => value.trim()).find(value => value.startsWith(prefix));
  return cookie ? decodeURIComponent(cookie.slice(prefix.length)) : undefined;
}

export async function request<T>(path: string, options: RequestInit = {}, _retried = false): Promise<T> {
  const headers = new Headers(options.headers);
  if (typeof options.body === 'string' && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  if (options.method && !['GET', 'HEAD', 'OPTIONS'].includes(options.method)) {
    const cookieName = path === '/api/v1/auth/login' ? 'preidr_login_csrf' : 'preidr_csrf';
    const cookie = readCookie(cookieName);
    if (cookie) headers.set('X-CSRF-Token', cookie);
  }
  const response = await fetch(path, { ...options, headers, credentials: 'include' });
  if (response.status === 401 && !_retried && !path.startsWith('/api/v1/auth/')) {
    const refreshed = await restoreSession().catch(() => undefined);
    if (refreshed) return request<T>(path, options, true);
    if (refreshed === null && !options.signal?.aborted) window.dispatchEvent(new Event('preidr:session-expired'));
  }
  if (response.status === 204) return undefined as T;
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload?.detail;
    const validation = Array.isArray(detail) ? detail
      .filter(item => typeof item?.msg === 'string')
      .map(item => {
        const field = Array.isArray(item.loc) ? item.loc.slice(1).join('.') : '';
        return field ? `${field}: ${item.msg}` : item.msg;
      }).join(' ? ') : '';
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : (validation || detail?.message || `Request failed (${response.status}).`),
      detail?.code,
    );
  }
  if (payload === null) throw new ApiError(response.status, 'The backend returned an invalid response.');
  return payload as T;
}

export interface PortalUser {
  email: string;
  display_name: string;
  permissions: string[];
}

const currentSession = () => request<PortalUser>('/api/v1/auth/me', { cache: 'no-store' });

export async function signIn(email: string, password: string) {
  await request<void>('/api/v1/auth/csrf', { cache: 'no-store' });
  await request<{ user: PortalUser }>('/api/v1/auth/login', {
    method: 'POST', body: JSON.stringify({ email, password }), cache: 'no-store',
  });
  try {
    return await currentSession();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      throw new ApiError(401, 'The browser did not retain the sign-in session. Allow cookies for this portal address and try again.');
    }
    throw error;
  }
}

async function readSession() {
  try {
    return await currentSession();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}

async function refreshSession() {
  // Another tab may have rotated the refresh cookie while this tab waited.
  const user = await readSession();
  if (user || !readCookie('preidr_csrf')) return user;
  try {
    const result = await request<{ user: PortalUser }>('/api/v1/auth/refresh', {
      method: 'POST', cache: 'no-store',
    });
    return result.user;
  } catch (error) {
    if (error instanceof ApiError && (error.status === 401 || error.code === 'CSRF_VALIDATION_FAILED')) return null;
    throw error;
  }
}

let sessionRequest: Promise<PortalUser | null> | undefined;
export function restoreSession() {
  sessionRequest ??= readSession().then(user => {
    if (user || !readCookie('preidr_csrf')) return user;
    return navigator.locks?.request('provider-preidr-session-refresh', refreshSession) ?? refreshSession();
  }).finally(() => { sessionRequest = undefined; });
  return sessionRequest;
}

export const signOut = () => request<void>('/api/v1/auth/logout', { method: 'POST' });
