import { createContext, useCallback, useContext, useEffect, useMemo, useReducer } from "react";
import type { ReactNode } from "react";
import { authService } from "../services/authService";
import { authReducer, initialAuthState, type AuthUser } from "./authState";

interface AuthContextValue {
  user: AuthUser | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);
let initialSessionRequest: Promise<AuthUser> | null = null;

function loadInitialSession(): Promise<AuthUser> {
  initialSessionRequest ??= authService.refresh();
  return initialSessionRequest;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(authReducer, initialAuthState);

  const logout = useCallback(async () => {
    await authService.logout();
    dispatch({ type: "LOGOUT" });
  }, []);

  useEffect(() => {
    let active = true;
    const expired = () => dispatch({ type: "SESSION_EXPIRED" });
    window.addEventListener("preidr:session-expired", expired);
    void loadInitialSession()
      .then((currentUser) => { if (active) dispatch({ type: "AUTHENTICATED", user: currentUser }); })
      .catch(() => { if (active) dispatch({ type: "ANONYMOUS" }); });
    return () => {
      active = false;
      window.removeEventListener("preidr:session-expired", expired);
    };
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    try {
      dispatch({ type: "BOOTSTRAP_STARTED" });
      dispatch({ type: "AUTHENTICATED", user: await authService.login(email, password) });
    } catch (error) {
      dispatch({ type: "ANONYMOUS" });
      throw error;
    }
  }, []);

  const value = useMemo(() => ({ user: state.user, loading: state.loading, login, logout }), [state, login, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider.");
  return context;
}
