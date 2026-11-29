import { api, ApiError, isNetworkError } from '../api/client';
import type { AttemptSubmit, AttemptSummary, Catalog } from '../api/types';
import { db, type LocalAttempt } from '../db/db';
import { scoreOf } from '../quiz/engine';
import { setReachable } from './connectivity';

/** Downloads all published tests into IndexedDB (replacing the previous copy). */
export async function syncCatalog(): Promise<boolean> {
  try {
    const catalog = await api<Catalog>('/api/tests');
    await db.transaction('rw', db.groups, db.tests, db.kv, async () => {
      await db.groups.clear();
      await db.tests.clear();
      await db.groups.bulkPut(catalog.groups);
      await db.tests.bulkPut(catalog.tests);
      await db.kv.put({ key: 'catalogFetchedAt', value: catalog.fetchedAt });
    });
    setReachable(true);
    return true;
  } catch (e) {
    if (isNetworkError(e)) setReachable(false);
    return false;
  }
}

/** Refreshes the local copy of the user's attempt history (keeps attempts that are still pending). */
export async function syncHistory(userId: string): Promise<boolean> {
  try {
    const list = await api<AttemptSummary[]>('/api/attempts');
    await db.transaction('rw', db.attempts, async () => {
      const serverIds = new Set(list.map((a) => a.id));
      const local = await db.attempts.where('userId').equals(userId).toArray();
      const stale = local.filter((a) => !a.pending && !serverIds.has(a.id)).map((a) => a.id);
      await db.attempts.bulkDelete(stale);
      const existing = new Map(local.map((a) => [a.id, a]));
      await db.attempts.bulkPut(list.map((a) => ({ ...existing.get(a.id), ...a, pending: false })));
    });
    setReachable(true);
    return true;
  } catch (e) {
    if (isNetworkError(e)) setReachable(false);
    return false;
  }
}

function toLocal(userId: string, p: AttemptSubmit): LocalAttempt {
  return {
    id: p.id,
    testId: p.testId,
    testTitle: p.testTitle,
    feedbackMode: p.feedbackMode,
    shuffleQuestions: p.shuffleQuestions,
    shuffleOptions: p.shuffleOptions,
    startedAt: p.startedAt,
    finishedAt: p.finishedAt,
    ...scoreOf(p.answers),
    userId,
    userEmail: null,
    userName: null,
    answers: p.answers,
    pending: true,
  };
}

/** Stores a finished attempt locally and queues it for upload; removes the in-progress copy. */
export async function queueAttempt(userId: string, payload: AttemptSubmit, inProgressKey?: string) {
  await db.transaction('rw', db.pending, db.attempts, db.inProgress, async () => {
    await db.pending.put({ id: payload.id, userId, payload, createdAt: new Date().toISOString(), tries: 0 });
    await db.attempts.put(toLocal(userId, payload));
    if (inProgressKey) await db.inProgress.delete(inProgressKey);
  });
}

export interface FlushResult {
  sent: number;
  failed: number;
  remaining: number;
}

let flushing: Promise<FlushResult> | null = null;

/**
 * Sends queued attempts one by one. Safe to call repeatedly: the server deduplicates by attempt id,
 * and concurrent calls share one run. Stops at the first network error.
 */
export function flushPending(userId: string): Promise<FlushResult> {
  if (!flushing) {
    flushing = doFlush(userId).finally(() => {
      flushing = null;
    });
  }
  return flushing;
}

async function doFlush(userId: string): Promise<FlushResult> {
  const queue = (await db.pending.where('userId').equals(userId).toArray()).sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  let sent = 0;
  let failed = 0;
  for (const item of queue) {
    try {
      await api('/api/attempts', { method: 'POST', json: item.payload });
      await db.transaction('rw', db.pending, db.attempts, async () => {
        await db.pending.delete(item.id);
        await db.attempts.update(item.id, { pending: false });
      });
      sent++;
      setReachable(true);
    } catch (e) {
      if (isNetworkError(e)) {
        setReachable(false);
        break;
      }
      if (e instanceof ApiError && e.status === 401) break; // signed out: keep the queue for the next sign-in
      // Rejected by the server (validation, unknown test): keep it, but record the reason so it is visible.
      failed++;
      await db.pending.update(item.id, { tries: item.tries + 1, lastError: e instanceof Error ? e.message : String(e) });
    }
  }
  const remaining = await db.pending.where('userId').equals(userId).count();
  return { sent, failed, remaining };
}
