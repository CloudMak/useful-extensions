import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { api, isNetworkError, isUnauthorized, onUnauthorized } from '../api/client';
import type { User } from '../api/types';
import { applyLanguage, getLanguageChoice, type Lang } from '../i18n';
import { setReachable } from '../sync/connectivity';

const USER_KEY = 'qt_user';

type Status = 'loading' | 'authenticated' | 'anonymous';

interface AuthState {
  status: Status;
  user: User | null;
  isAdmin: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, displayName: string) => Promise<void>;
  logout: () => Promise<void>;
  setUser: (u: User) => void;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

function readCachedUser(): User | null {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as User) : null;
  } catch {
    return null;
  }
}

function cacheUser(user: User | null) {
  try {
    if (user) localStorage.setItem(USER_KEY, JSON.stringify(user));
    else localStorage.removeItem(USER_KEY);
  } catch {
    /* ignore */
  }
}

/** The profile language wins over the local choice when it is set. */
function syncLanguage(user: User) {
  if (user.language === 'en' || user.language === 'ru') {
    if (getLanguageChoice() !== user.language) applyLanguage(user.language as Lang);
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  // Offline-first: a previously signed-in user is shown immediately, even without network.
  const [user, setUserState] = useState<User | null>(() => readCachedUser());
  const [status, setStatus] = useState<Status>(() => (readCachedUser() ? 'authenticated' : 'loading'));

  const setUser = useCallback((u: User | null) => {
    cacheUser(u);
    setUserState(u);
    setStatus(u ? 'authenticated' : 'anonymous');
    if (u) syncLanguage(u);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const me = await api<User>('/api/auth/me');
      setReachable(true);
      setUser(me);
    } catch (e) {
      if (isUnauthorized(e)) setUser(null);
      else if (isNetworkError(e)) {
        setReachable(false);
        // Keep the cached session: offline mode must not sign the user out.
        setStatus(readCachedUser() ? 'authenticated' : 'anonymous');
      } else setStatus(readCachedUser() ? 'authenticated' : 'anonymous');
    }
  }, [setUser]);

  useEffect(() => {
    void refresh();
    return onUnauthorized(() => setUser(null));
  }, [refresh, setUser]);

  const login = useCallback(
    async (email: string, password: string) => {
      setUser(await api<User>('/api/auth/login', { method: 'POST', json: { email, password } }));
    },
    [setUser],
  );

  const register = useCallback(
    async (email: string, password: string, displayName: string) => {
      setUser(await api<User>('/api/auth/register', { method: 'POST', json: { email, password, displayName } }));
    },
    [setUser],
  );

  const logout = useCallback(async () => {
    await api('/api/auth/logout', { method: 'POST' }); // throws when offline: the server session must be revoked
    setUser(null);
  }, [setUser]);

  const value = useMemo<AuthState>(
    () => ({
      status,
      user,
      isAdmin: !!user?.roles.includes('Admin'),
      login,
      register,
      logout,
      setUser: (u: User) => setUser(u),
      refresh,
    }),
    [status, user, login, register, logout, setUser, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
