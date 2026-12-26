import { createContext, useCallback, useContext, useEffect, useMemo, useState, ReactNode } from "react";
import { api, tokenStore } from "./api";

export type Org = { id: string; name: string; plan: string; role: string };
type Me = { user: { id: string; email: string; name: string }; organizations: Org[] };

type AuthState = {
  loading: boolean;
  me: Me | null;
  org: Org | null;
  setOrgId: (id: string) => void;
  refresh: () => Promise<void>;
  signOut: () => void;
};

const Ctx = createContext<AuthState | null>(null);
const ORG_KEY = "sky_org";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [loading, setLoading] = useState(true);
  const [me, setMe] = useState<Me | null>(null);
  const [orgId, setOrgIdState] = useState<string | null>(localStorage.getItem(ORG_KEY));

  const refresh = useCallback(async () => {
    if (!tokenStore.get()) {
      setMe(null);
      setLoading(false);
      return;
    }
    try {
      const data = await api<Me>("/api/auth/me");
      setMe(data);
      if (!data.organizations.find((o) => o.id === orgId)) {
        const first = data.organizations[0]?.id ?? null;
        if (first) {
          localStorage.setItem(ORG_KEY, first);
          setOrgIdState(first);
        }
      }
    } catch {
      tokenStore.clear();
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, [orgId]);

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const org = useMemo(() => me?.organizations.find((o) => o.id === orgId) ?? me?.organizations[0] ?? null, [me, orgId]);

  const value: AuthState = {
    loading,
    me,
    org,
    setOrgId: (id) => {
      localStorage.setItem(ORG_KEY, id);
      setOrgIdState(id);
    },
    refresh,
    signOut: () => {
      tokenStore.clear();
      localStorage.removeItem(ORG_KEY);
      setMe(null);
      setOrgIdState(null);
    },
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth must be used inside AuthProvider");
  return v;
}
