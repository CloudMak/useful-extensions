import 'fake-indexeddb/auto';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AttemptSubmit } from '../api/types';
import { db, QuizDb, setDb } from '../db/db';
import { flushPending, queueAttempt, syncCatalog } from './sync';
import { isOnline } from './connectivity';

const payload = (id: string): AttemptSubmit => ({
  id,
  testId: 1,
  testTitle: 'T',
  shuffleQuestions: false,
  shuffleOptions: false,
  feedbackMode: 'immediate',
  startedAt: '2026-01-01T10:00:00Z',
  finishedAt: `2026-01-01T10:0${id.length % 10}:00Z`,
  answers: [
    { questionId: 1, questionKey: 'a', type: 'single', text: 'q', explanation: null, options: [], selected: [1], correct: [1], shownAnswer: false, isCorrect: true },
    { questionId: 2, questionKey: 'b', type: 'single', text: 'q', explanation: null, options: [], selected: [2], correct: [1], shownAnswer: false, isCorrect: false },
  ],
});

const json = (status: number, body: unknown) =>
  new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

let n = 0;
beforeEach(async () => {
  setDb(new QuizDb(`test-${n++}`));
  await db.open();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('attempt queue', () => {
  it('stores a finished attempt locally with its score and removes the in-progress copy', async () => {
    await db.inProgress.put({ key: 'u:1' } as never);
    await queueAttempt('u', payload('a1'), 'u:1');
    expect(await db.pending.count()).toBe(1);
    expect(await db.inProgress.count()).toBe(0);
    const local = await db.attempts.get('a1');
    expect(local).toMatchObject({ pending: true, correct: 1, total: 2, scorePercent: 50 });
  });

  it('keeps attempts queued while offline', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await queueAttempt('u', payload('a1'), undefined);
    await queueAttempt('u', payload('a22'), undefined);
    const r = await flushPending('u');
    expect(r).toEqual({ sent: 0, failed: 0, remaining: 2 });
    expect(isOnline()).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(1); // stops at the first network error
  });

  it('sends queued attempts when the network returns, oldest first', async () => {
    await queueAttempt('u', payload('a22'), undefined);
    await new Promise((r) => setTimeout(r, 5));
    await queueAttempt('u', payload('a1'), undefined);
    const fetchMock = vi.fn().mockImplementation(async () => json(200, { status: 'created' }));
    vi.stubGlobal('fetch', fetchMock);

    const r = await flushPending('u');
    expect(r).toEqual({ sent: 2, failed: 0, remaining: 0 });
    const sentIds = fetchMock.mock.calls.map((c) => JSON.parse(c[1].body).id);
    expect(sentIds).toEqual(['a22', 'a1']);
    expect((await db.attempts.get('a1'))?.pending).toBe(false);
    expect(isOnline()).toBe(true);
  });

  it('treats a duplicate (already stored) attempt as sent', async () => {
    await queueAttempt('u', payload('a1'), undefined);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json(200, { status: 'exists' })));
    expect((await flushPending('u')).remaining).toBe(0);
  });

  it('keeps rejected attempts with the error and continues with the rest', async () => {
    await queueAttempt('u', payload('bad'), undefined);
    await new Promise((r) => setTimeout(r, 5));
    await queueAttempt('u', payload('good'), undefined);
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async (_url: string, init: RequestInit) =>
        JSON.parse(String(init.body)).id === 'bad' ? json(422, { error: 'test_not_found', message: 'test not found' }) : json(200, {}),
      ),
    );
    const r = await flushPending('u');
    expect(r).toEqual({ sent: 1, failed: 1, remaining: 1 });
    expect(await db.pending.get('bad')).toMatchObject({ tries: 1, lastError: 'test not found' });
  });

  it('only sends the current user queue', async () => {
    await queueAttempt('other', payload('x'), undefined);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    expect(await flushPending('u')).toEqual({ sent: 0, failed: 0, remaining: 0 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('concurrent flushes share one run (no double sending)', async () => {
    await queueAttempt('u', payload('a1'), undefined);
    const fetchMock = vi.fn().mockImplementation(async () => json(200, {}));
    vi.stubGlobal('fetch', fetchMock);
    await Promise.all([flushPending('u'), flushPending('u'), flushPending('u')]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe('catalog', () => {
  it('replaces the cached tests', async () => {
    await db.tests.put({ id: 99 } as never);
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(json(200, { groups: [{ id: 1, title: 'G', order: 0 }], tests: [{ id: 1, groupId: 1, questions: [] }], fetchedAt: 'now' })),
    );
    expect(await syncCatalog()).toBe(true);
    expect((await db.tests.toArray()).map((t) => t.id)).toEqual([1]);
    expect(await db.groups.count()).toBe(1);
  });

  it('keeps the cached tests when offline', async () => {
    await db.tests.put({ id: 99 } as never);
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
    expect(await syncCatalog()).toBe(false);
    expect(await db.tests.count()).toBe(1);
  });
});
