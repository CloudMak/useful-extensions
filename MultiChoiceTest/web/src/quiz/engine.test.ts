import { describe, expect, it } from 'vitest';
import type { TestDto } from '../api/types';
import {
  buildAnswers,
  createSession,
  finish,
  goTo,
  isCorrect,
  isLocked,
  percent,
  selectSingle,
  showAnswer,
  shuffle,
  statsByTest,
  submitMultiple,
  toggleMultiple,
} from './engine';

const test: TestDto = {
  id: 5,
  groupId: 1,
  key: 'prepositions-week-1',
  title: 'Prepositions',
  description: '',
  settings: { shuffleQuestions: true, shuffleOptions: true },
  order: 0,
  updatedAt: '2026-01-01T00:00:00Z',
  questions: [
    {
      id: 10,
      key: 'depend-on',
      type: 'single',
      text: 'It depends ___ the weather.',
      explanation: 'depend on',
      options: [
        { number: 1, text: 'on' },
        { number: 2, text: 'of' },
        { number: 3, text: 'from' },
      ],
      correct: [1],
    },
    {
      id: 11,
      key: 'since-for',
      type: 'multiple',
      text: 'Which are correct?',
      explanation: null,
      options: [
        { number: 1, text: 'a' },
        { number: 2, text: 'b' },
        { number: 3, text: 'c' },
      ],
      correct: [1, 3],
    },
    {
      id: 12,
      key: 'third',
      type: 'single',
      text: 'Third',
      explanation: null,
      options: [
        { number: 1, text: 'x' },
        { number: 2, text: 'y' },
      ],
      correct: [2],
    },
  ],
};

/** Deterministic RNG for shuffling tests. */
function seeded(seed: number) {
  return () => {
    seed = (seed * 1664525 + 1013904223) % 4294967296;
    return seed / 4294967296;
  };
}

const immediate = { shuffleQuestions: false, shuffleOptions: false, feedbackMode: 'immediate' as const };
const atEnd = { shuffleQuestions: false, shuffleOptions: false, feedbackMode: 'end' as const };

describe('scoring', () => {
  it('is all-or-nothing', () => {
    expect(isCorrect([1], [1])).toBe(true);
    expect(isCorrect([3, 1], [1, 3])).toBe(true);
    expect(isCorrect([1], [1, 3])).toBe(false);
    expect(isCorrect([1, 2, 3], [1, 3])).toBe(false);
    expect(isCorrect([], [1])).toBe(false);
  });

  it('counts Show answer as wrong', () => {
    expect(isCorrect([1], [1], true)).toBe(false);
  });

  it('rounds percentages', () => {
    expect(percent(2, 3)).toBe(67);
    expect(percent(0, 0)).toBe(0);
    expect(percent(5, 5)).toBe(100);
  });
});

describe('session', () => {
  it('keeps number order without shuffling', () => {
    const s = createSession(test, immediate, 'u');
    expect(s.items.map((i) => i.questionId)).toEqual([10, 11, 12]);
    expect(s.items[0].optionOrder).toEqual([1, 2, 3]);
    expect(s.key).toBe('u:5');
  });

  it('shuffles questions and options as a permutation', () => {
    const s = createSession(test, { ...immediate, shuffleQuestions: true, shuffleOptions: true }, 'u', new Date(), seeded(42));
    expect(s.items.map((i) => i.questionId).sort()).toEqual([10, 11, 12]);
    for (const item of s.items) expect([...item.optionOrder].sort()).toEqual(test.questions.find((q) => q.id === item.questionId)!.options.map((o) => o.number));
    expect(shuffle([1, 2, 3, 4, 5], seeded(1))).not.toEqual([1, 2, 3, 4, 5]);
  });

  it('locks a single question after answering in immediate mode', () => {
    let s = createSession(test, immediate, 'u');
    s = selectSingle(s, 0, 2);
    expect(isLocked(s.items[0], s.settings)).toBe(true);
    s = selectSingle(s, 0, 1); // ignored
    expect(s.items[0].selected).toEqual([2]);
  });

  it('lets the student change answers in at-the-end mode', () => {
    let s = createSession(test, atEnd, 'u');
    s = selectSingle(s, 0, 2);
    s = selectSingle(s, 0, 1);
    expect(s.items[0].selected).toEqual([1]);
    expect(isLocked(s.items[0], s.settings)).toBe(false);
  });

  it('multiple choice needs Submit and a non-empty selection', () => {
    let s = createSession(test, immediate, 'u');
    s = submitMultiple(s, 1);
    expect(s.items[1].submitted).toBe(false);
    s = toggleMultiple(s, 1, 3);
    s = toggleMultiple(s, 1, 1);
    s = toggleMultiple(s, 1, 2);
    s = toggleMultiple(s, 1, 2);
    s = submitMultiple(s, 1);
    expect(s.items[1].selected).toEqual([1, 3]);
    expect(isLocked(s.items[1], s.settings)).toBe(true);
  });

  it('Show answer locks the question in any mode and counts it wrong', () => {
    let s = createSession(test, atEnd, 'u');
    s = selectSingle(s, 0, 1);
    s = showAnswer(s, 0);
    expect(isLocked(s.items[0], s.settings)).toBe(true);
    expect(buildAnswers(s)[0]).toMatchObject({ isCorrect: false, shownAnswer: true, selected: [1] });
  });

  it('builds an attempt with snapshot and score', () => {
    let s = createSession(test, { ...atEnd, shuffleOptions: true }, 'u', new Date('2026-01-01T10:00:00Z'), seeded(7));
    s = selectSingle(s, 0, 1);
    s = toggleMultiple(s, 1, 1);
    s = goTo(s, 2);
    expect(s.current).toBe(2);
    s = selectSingle(s, 2, 2);
    const a = finish(s, new Date('2026-01-01T10:05:00Z'));
    expect(a.id).toBe(s.attemptId);
    expect(a.feedbackMode).toBe('end');
    expect(a.answers.map((x) => x.isCorrect)).toEqual([true, false, true]);
    expect(a.answers[1].options.map((o) => o.number)).toEqual(s.items[1].optionOrder);
    expect(a.finishedAt).toBe('2026-01-01T10:05:00.000Z');
  });
});

describe('stats', () => {
  it('computes last, best and count per test', () => {
    const stats = statsByTest([
      { testId: 1, finishedAt: '2026-01-01', scorePercent: 50 },
      { testId: 1, finishedAt: '2026-01-03', scorePercent: 70 },
      { testId: 1, finishedAt: '2026-01-02', scorePercent: 90 },
      { testId: 2, finishedAt: '2026-01-01', scorePercent: 10 },
    ]);
    expect(stats.get(1)).toEqual({ attempts: 3, last: 70, best: 90 });
    expect(stats.get(2)).toEqual({ attempts: 1, last: 10, best: 10 });
    expect(stats.get(3)).toBeUndefined();
  });
});
