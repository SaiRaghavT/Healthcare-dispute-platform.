export interface AuthUser {
  user_id: string;
  email: string;
  display_name: string;
  roles: string[];
  permissions: string[];
}

export interface AuthState {
  user: AuthUser | null;
  loading: boolean;
}

export type AuthAction =
  | { type: "BOOTSTRAP_STARTED" }
  | { type: "AUTHENTICATED"; user: AuthUser }
  | { type: "ANONYMOUS" }
  | { type: "LOGOUT" }
  | { type: "SESSION_EXPIRED" };

export const initialAuthState: AuthState = { user: null, loading: true };

export function authReducer(state: AuthState, action: AuthAction): AuthState {
  switch (action.type) {
    case "BOOTSTRAP_STARTED":
      return { ...state, loading: true };
    case "AUTHENTICATED":
      return { user: action.user, loading: false };
    case "ANONYMOUS":
    case "LOGOUT":
    case "SESSION_EXPIRED":
      return { user: null, loading: false };
    default:
      return state;
  }
}

export function protectedViewAllowed(state: AuthState): boolean {
  return !state.loading && state.user !== null;
}

export function authHttpEffect(status: number): "session-expired" | "forbidden" | "none" {
  if (status === 401) return "session-expired";
  if (status === 403) return "forbidden";
  return "none";
}
