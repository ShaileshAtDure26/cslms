import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, login as apiLogin, logout as apiLogout, onAuthChange, refreshSession } from "../api/api";
import type { Me } from "../api/types";

type State = { status: "loading" } | { status: "anon" } | { status: "authed"; me: Me };

interface AuthCtx {
  state: State;
  signIn: (email: string, password: string, totp?: string) => Promise<void>;
  signOut: () => Promise<void>;
  reload: () => Promise<void>;
}

const Ctx = createContext<AuthCtx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ status: "loading" });

  const loadMe = useCallback(async () => {
    try {
      setState({ status: "authed", me: await api<Me>("/api/v1/auth/me") });
    } catch {
      setState({ status: "anon" });
    }
  }, []);

  useEffect(() => {
    // Restore the session from the HttpOnly refresh cookie (if any).
    refreshSession().then((ok) => (ok ? loadMe() : setState({ status: "anon" })));
    return onAuthChange((authed) => {
      if (!authed) setState({ status: "anon" });
    });
  }, [loadMe]);

  const signIn = useCallback(
    async (email: string, password: string, totp?: string) => {
      await apiLogin(email, password, totp);
      await loadMe();
    },
    [loadMe],
  );

  const signOut = useCallback(async () => {
    await apiLogout();
    setState({ status: "anon" });
  }, []);

  return <Ctx.Provider value={{ state, signIn, signOut, reload: loadMe }}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAuth outside AuthProvider");
  return c;
}

export function useMe(): Me {
  const { state } = useAuth();
  if (state.status !== "authed") throw new Error("not signed in");
  return state.me;
}

export const can = (me: Me, perm: string) => me.permissions.includes(perm);
