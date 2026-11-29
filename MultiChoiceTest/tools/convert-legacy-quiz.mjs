#!/usr/bin/env node
// Converts the older "english_errors_quiz.json" format (schemaVersion 1.0, options with letter ids,
// correctOptionId) into the QuizTrainer import format (version 1).
//
// Usage: node tools/convert-legacy-quiz.mjs <input.json> <output.json> [test-key]

import { readFileSync, writeFileSync } from 'node:fs';
import { basename } from 'node:path';

const [, , input, output, keyArg] = process.argv;
if (!input || !output) {
  console.error('Usage: node tools/convert-legacy-quiz.mjs <input.json> <output.json> [test-key]');
  process.exit(1);
}

const src = JSON.parse(readFileSync(input, 'utf8'));
const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
const key = keyArg ?? (slug(basename(input, '.json')) || 'imported-test');

const questions = src.questions.map((q, i) => {
  const options = q.options.map((o, n) => ({ number: n + 1, text: o.text }));
  const correctIds = Array.isArray(q.correctOptionIds) ? q.correctOptionIds : [q.correctOptionId];
  const correct = correctIds.map((id) => q.options.findIndex((o) => o.id === id) + 1);
  if (correct.some((n) => n < 1)) throw new Error(`${q.id ?? i}: correct option not found`);

  const parts = [q.question?.trim()];
  if (q.originalSentence) parts.push(`«${q.originalSentence.trim()}»`);
  if (q.context) parts.push(q.context.trim());

  return {
    key: slug(q.id ?? `q${i + 1}`),
    type: correct.length > 1 ? 'multiple' : 'single',
    text: parts.filter(Boolean).join('\n\n'),
    options,
    correct,
    ...(q.explanation ? { explanation: q.explanation } : {}),
  };
});

const out = {
  version: 1,
  key,
  title: src.title,
  description: src.description ?? '',
  settings: {
    shuffleQuestions: src.settings?.shuffleQuestions ?? true,
    shuffleOptions: src.settings?.shuffleOptions ?? true,
  },
  questions,
};

writeFileSync(output, JSON.stringify(out, null, 2) + '\n', 'utf8');
console.log(`Wrote ${questions.length} questions to ${output} (key: ${key})`);
