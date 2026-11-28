import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, getToken, setToken, type AuthResponse, type User } from "@/lib/api";

interface AuthState {
  user: User | null;
  loading: boolean;
  canEdit: boolean;
  isOwner: boolean;
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string, name: string, inviteCode?: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(() => Boolean(getToken()));
  const qc = useQueryClient();

  const logout = useCallback(() => {
    setToken(null);
    setUser(null);
    qc.clear();
  }, [qc]);

  useEffect(() => {
    if (!getToken()) return;
    let cancelled = false;
    // Keep the session through an API restart: only a 401 means the token is bad.
    const check = async () => {
      for (let attempt = 0; attempt < 10 && !cancelled; attempt++) {
        try {
          const me = await api<User>("/auth/me");
          if (!cancelled) setUser(me);
          return;
        } catch (e) {
          if (e instanceof ApiError && e.status >= 400 && e.status < 500) {
            setToken(null);
            return;
          }
          await new Promise((r) => setTimeout(r, 1500));
        }
      }
    };
    check().finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const onUnauthorized = () => logout();
    window.addEventListener("devatlas:unauthorized", onUnauthorized);
    return () => window.removeEventListener("devatlas:unauthorized", onUnauthorized);
  }, [logout]);

  const accept = (res: AuthResponse) => {
    setToken(res.token);
    qc.clear();
    setUser(res.user);
  };

  const value = useMemo<AuthState>(
    () => ({
      user,
      loading,
      canEdit: user?.role === "maintainer" || user?.role === "owner",
      isOwner: user?.role === "owner",
      login: async (email, password) => accept(await api<AuthResponse>("/auth/login", { body: { email, password } })),
      signup: async (email, password, name, inviteCode) =>
        accept(await api<AuthResponse>("/auth/signup", { body: { email, password, name, invite_code: inviteCode || undefined } })),
      logout,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [user, loading, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
