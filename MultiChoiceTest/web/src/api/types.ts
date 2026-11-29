export type QuestionType = 'single' | 'multiple';
export type FeedbackMode = 'immediate' | 'end';

export interface User {
  id: string;
  email: string;
  displayName: string | null;
  roles: string[];
  language: string | null;
  hasPassword: boolean;
}

export interface AuthConfig {
  googleEnabled: boolean;
  registrationEnabled: boolean;
}

export interface Group {
  id: number;
  title: string;
  order: number;
}

export interface OptionDto {
  number: number;
  text: string;
}

export interface QuestionDto {
  id: number;
  key: string;
  type: QuestionType;
  text: string;
  explanation: string | null;
  options: OptionDto[];
  correct: number[];
}

export interface TestDto {
  id: number;
  groupId: number;
  key: string;
  title: string;
  description: string;
  settings: { shuffleQuestions: boolean; shuffleOptions: boolean };
  order: number;
  updatedAt: string;
  questions: QuestionDto[];
}

export interface Catalog {
  groups: Group[];
  tests: TestDto[];
  fetchedAt: string;
}

export interface AttemptAnswer {
  questionId: number;
  questionKey: string;
  type: QuestionType;
  text: string;
  explanation: string | null;
  /** Options in the order they were shown. */
  options: OptionDto[];
  selected: number[];
  correct: number[];
  shownAnswer: boolean;
  isCorrect: boolean;
}

export interface AttemptSubmit {
  id: string;
  testId: number;
  testTitle: string;
  shuffleQuestions: boolean;
  shuffleOptions: boolean;
  feedbackMode: FeedbackMode;
  startedAt: string;
  finishedAt: string;
  answers: AttemptAnswer[];
}

export interface AttemptSummary {
  id: string;
  testId: number;
  testTitle: string;
  feedbackMode: FeedbackMode;
  shuffleQuestions: boolean;
  shuffleOptions: boolean;
  startedAt: string;
  finishedAt: string;
  correct: number;
  total: number;
  scorePercent: number;
  userId: string;
  userEmail: string | null;
  userName: string | null;
}

export interface AttemptDetail {
  summary: AttemptSummary;
  answers: AttemptAnswer[];
}

// ---------- admin ----------
export interface AdminTestListItem {
  id: number;
  groupId: number;
  key: string;
  title: string;
  isPublished: boolean;
  order: number;
  questionCount: number;
  updatedAt: string;
}

export interface AdminGroup {
  id: number;
  title: string;
  order: number;
  tests: AdminTestListItem[];
}

export interface AdminOption {
  number: number;
  text: string;
  isCorrect: boolean;
}

export interface AdminQuestion {
  id: number;
  key: string;
  type: QuestionType;
  text: string;
  explanation: string | null;
  order: number;
  options: AdminOption[];
}

export interface AdminTest {
  id: number;
  groupId: number;
  key: string;
  title: string;
  description: string;
  shuffleQuestions: boolean;
  shuffleOptions: boolean;
  isPublished: boolean;
  updatedAt: string;
  questions: AdminQuestion[];
}

export interface ImportPlan {
  isNew: boolean;
  testId: number | null;
  key: string;
  title: string;
  testChanged: boolean;
  created: string[];
  updated: string[];
  unchanged: string[];
  removed: string[];
}

export interface ImportPreview {
  valid: boolean;
  errors: string[];
  warnings: string[];
  plan: ImportPlan | null;
}

export interface AdminUser {
  id: string;
  email: string;
  displayName: string | null;
  roles: string[];
  isBlocked: boolean;
  hasPassword: boolean;
  hasGoogle: boolean;
  createdAt: string;
  lastSeenAt: string | null;
  activeSessions: number;
  attemptCount: number;
}
