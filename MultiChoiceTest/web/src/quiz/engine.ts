import type { AttemptAnswer, AttemptSubmit, QuestionDto, TestDto } from '../api/types';
import type { AttemptSettings, InProgressAttempt, SessionItem } from '../db/db';

export type Rng = () => number;

/** Fisher–Yates shuffle returning a new array. */
export function shuffle<T>(items: readonly T[], rng: Rng = Math.random): T[] {
  const a = items.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

export function uuid(): string {
  const c: Crypto = globalThis.crypto;
  if (typeof c.randomUUID === 'function') return c.randomUUID();
  // Fallback for non-secure contexts (plain http on a LAN IP), where randomUUID is missing.
  const b = new Uint8Array(16);
  c.getRandomValues(b);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** All-or-nothing: correct only when the selection exactly matches; "Show answer" always makes it wrong. */
export function isCorrect(selected: readonly number[], correct: readonly number[], shownAnswer = false): boolean {
  if (shownAnswer || correct.length === 0) return false;
  const s = new Set(selected);
  return s.size === new Set(correct).size && correct.every((n) => s.has(n));
}

export const percent = (correct: number, total: number) => (total <= 0 ? 0 : Math.round((100 * correct) / total));

export function createSession(
  test: TestDto,
  settings: AttemptSettings,
  userId: string,
  now: Date = new Date(),
  rng: Rng = Math.random,
): InProgressAttempt {
  const questions = settings.shuffleQuestions ? shuffle(test.questions, rng) : test.questions.slice();
  const items: SessionItem[] = questions.map((q) => {
    const numbers = q.options.map((o) => o.number).sort((a, b) => a - b);
    return {
      questionId: q.id,
      optionOrder: settings.shuffleOptions ? shuffle(numbers, rng) : numbers,
      selected: [],
      submitted: false,
      shownAnswer: false,
    };
  });
  return {
    key: `${userId}:${test.id}`,
    userId,
    testId: test.id,
    attemptId: uuid(),
    testTitle: test.title,
    test,
    settings,
    startedAt: now.toISOString(),
    current: 0,
    items,
    updatedAt: now.toISOString(),
  };
}

export function questionOf(session: InProgressAttempt, item: SessionItem): QuestionDto {
  const q = session.test.questions.find((x) => x.id === item.questionId);
  if (!q) throw new Error(`Question ${item.questionId} is missing from the snapshot`);
  return q;
}

/** A locked question no longer accepts changes. */
export function isLocked(item: SessionItem, settings: AttemptSettings): boolean {
  return item.shownAnswer || (settings.feedbackMode === 'immediate' && item.submitted);
}

/** Whether the right/wrong state and the explanation should be visible now. */
export function showsFeedback(item: SessionItem, settings: AttemptSettings): boolean {
  return item.shownAnswer || (settings.feedbackMode === 'immediate' && item.submitted);
}

export const isAnswered = (item: SessionItem) => item.shownAnswer || item.submitted || item.selected.length > 0;

function update(session: InProgressAttempt, index: number, change: (item: SessionItem) => SessionItem): InProgressAttempt {
  const item = session.items[index];
  if (!item || isLocked(item, session.settings)) return session;
  const items = session.items.slice();
  items[index] = change(item);
  return { ...session, items, updatedAt: new Date().toISOString() };
}

/** Single choice: picking an option is the answer (it locks the question in immediate mode). */
export const selectSingle = (s: InProgressAttempt, index: number, option: number) =>
  update(s, index, (it) => ({ ...it, selected: [option], submitted: true }));

/** Multiple choice: toggling only changes the draft selection until Submit. */
export const toggleMultiple = (s: InProgressAttempt, index: number, option: number) =>
  update(s, index, (it) => ({
    ...it,
    selected: it.selected.includes(option) ? it.selected.filter((n) => n !== option) : [...it.selected, option].sort((a, b) => a - b),
    submitted: false,
  }));

export const submitMultiple = (s: InProgressAttempt, index: number) =>
  update(s, index, (it) => (it.selected.length === 0 ? it : { ...it, submitted: true }));

export const showAnswer = (s: InProgressAttempt, index: number) =>
  update(s, index, (it) => ({ ...it, shownAnswer: true, submitted: true }));

export const goTo = (s: InProgressAttempt, index: number): InProgressAttempt =>
  index < 0 || index >= s.items.length ? s : { ...s, current: index, updatedAt: new Date().toISOString() };

export function buildAnswers(session: InProgressAttempt): AttemptAnswer[] {
  return session.items.map((item) => {
    const q = questionOf(session, item);
    const byNumber = new Map(q.options.map((o) => [o.number, o]));
    return {
      questionId: q.id,
      questionKey: q.key,
      type: q.type,
      text: q.text,
      explanation: q.explanation,
      options: item.optionOrder.map((n) => byNumber.get(n)!).filter(Boolean),
      selected: item.selected.slice().sort((a, b) => a - b),
      correct: q.correct.slice().sort((a, b) => a - b),
      shownAnswer: item.shownAnswer,
      isCorrect: isCorrect(item.selected, q.correct, item.shownAnswer),
    };
  });
}

export function finish(session: InProgressAttempt, now: Date = new Date()): AttemptSubmit {
  return {
    id: session.attemptId,
    testId: session.testId,
    testTitle: session.testTitle,
    shuffleQuestions: session.settings.shuffleQuestions,
    shuffleOptions: session.settings.shuffleOptions,
    feedbackMode: session.settings.feedbackMode,
    startedAt: session.startedAt,
    finishedAt: now.toISOString(),
    answers: buildAnswers(session),
  };
}

export function scoreOf(answers: readonly AttemptAnswer[]) {
  const correct = answers.filter((a) => a.isCorrect).length;
  return { correct, total: answers.length, scorePercent: percent(correct, answers.length) };
}

export interface TestStats {
  attempts: number;
  last: number | null;
  best: number | null;
}

/** Last / best percentage and attempt count per test from a list of finished attempts. */
export function statsByTest(attempts: readonly { testId: number; finishedAt: string; scorePercent: number }[]): Map<number, TestStats> {
  const map = new Map<number, TestStats & { lastAt: string }>();
  for (const a of attempts) {
    const s = map.get(a.testId) ?? { attempts: 0, last: null, best: null, lastAt: '' };
    s.attempts++;
    s.best = s.best === null ? a.scorePercent : Math.max(s.best, a.scorePercent);
    if (a.finishedAt > s.lastAt) {
      s.lastAt = a.finishedAt;
      s.last = a.scorePercent;
    }
    map.set(a.testId, s);
  }
  return new Map([...map].map(([k, { attempts, last, best }]) => [k, { attempts, last, best }]));
}
