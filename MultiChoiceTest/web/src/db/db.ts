import Dexie, { type EntityTable } from 'dexie';
import type { AttemptAnswer, AttemptSubmit, AttemptSummary, FeedbackMode, Group, TestDto } from '../api/types';

export interface AttemptSettings {
  shuffleQuestions: boolean;
  shuffleOptions: boolean;
  feedbackMode: FeedbackMode;
}

/** An attempt that is in progress (paused or open), stored locally so it can be resumed. */
export interface InProgressAttempt {
  /** One unfinished attempt per test and user: `${userId}:${testId}`. */
  key: string;
  userId: string;
  testId: number;
  attemptId: string;
  testTitle: string;
  /** Snapshot of the test taken at start, so later content updates do not break a paused attempt. */
  test: TestDto;
  settings: AttemptSettings;
  startedAt: string;
  current: number;
  /** Question order + per-question displayed options and answer state. */
  items: SessionItem[];
  updatedAt: string;
}

export interface SessionItem {
  questionId: number;
  /** Option numbers in display order. */
  optionOrder: number[];
  selected: number[];
  /** Answer confirmed (single click / Submit). In immediate mode it locks the question. */
  submitted: boolean;
  shownAnswer: boolean;
}

/** Finished attempt waiting to be sent to the server. */
export interface PendingAttempt {
  id: string;
  userId: string;
  payload: AttemptSubmit;
  createdAt: string;
  tries: number;
  lastError?: string;
}

/** Locally known finished attempt (from the server or pending), used for history and stats offline. */
export interface LocalAttempt extends AttemptSummary {
  answers?: AttemptAnswer[];
  pending?: boolean;
}

export interface KeyValue {
  key: string;
  value: unknown;
}

export class QuizDb extends Dexie {
  groups!: EntityTable<Group, 'id'>;
  tests!: EntityTable<TestDto, 'id'>;
  inProgress!: EntityTable<InProgressAttempt, 'key'>;
  pending!: EntityTable<PendingAttempt, 'id'>;
  attempts!: EntityTable<LocalAttempt, 'id'>;
  kv!: EntityTable<KeyValue, 'key'>;

  constructor(name = 'quiztrainer') {
    super(name);
    this.version(1).stores({
      groups: 'id',
      tests: 'id, groupId',
      inProgress: 'key, userId',
      pending: 'id, userId',
      attempts: 'id, userId, testId, finishedAt',
      kv: 'key',
    });
  }
}

export let db = new QuizDb();

/** For tests: swap the database instance. */
export function setDb(instance: QuizDb) {
  db = instance;
}

export async function getKv<T>(key: string, fallback: T): Promise<T> {
  const row = await db.kv.get(key);
  return row ? (row.value as T) : fallback;
}

export async function setKv(key: string, value: unknown) {
  await db.kv.put({ key, value });
}
