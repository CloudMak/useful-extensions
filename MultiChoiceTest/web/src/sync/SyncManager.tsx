import { useEffect } from 'react';
import { useAuth } from '../auth/AuthContext';
import { db } from '../db/db';
import { subscribeOnline, isOnline } from './connectivity';
import { flushPending, syncCatalog, syncHistory } from './sync';

/** Downloads published tests and uploads queued attempts whenever the app is opened or regains network. */
export function SyncManager() {
  const { user, status } = useAuth();
  const userId = status === 'authenticated' ? user?.id : undefined;

  useEffect(() => {
    if (!userId) return;
    let cancelled = false;

    const fullSync = async () => {
      const ok = await syncCatalog();
      if (cancelled || !ok) return;
      await flushPending(userId);
      if (!cancelled) await syncHistory(userId);
    };

    const flushIfNeeded = async () => {
      if ((await db.pending.where('userId').equals(userId).count()) === 0) return;
      const r = await flushPending(userId);
      if (r.sent > 0 && !cancelled) await syncHistory(userId);
    };

    void fullSync();

    let wasOnline = isOnline();
    const unsubscribe = subscribeOnline(() => {
      const now = isOnline();
      if (now && !wasOnline) void fullSync();
      wasOnline = now;
    });
    const onVisible = () => {
      if (document.visibilityState === 'visible') void fullSync();
    };
    document.addEventListener('visibilitychange', onVisible);
    // Retry the queue periodically: navigator.onLine is unreliable in iOS standalone mode.
    const timer = window.setInterval(() => void flushIfNeeded(), 30_000);

    return () => {
      cancelled = true;
      unsubscribe();
      document.removeEventListener('visibilitychange', onVisible);
      window.clearInterval(timer);
    };
  }, [userId]);

  return null;
}
