import { useLiveQuery } from 'dexie-react-hooks';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router';
import type { TestDto } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { Spinner } from '../components/Layout';
import { db, getKv, setKv, type AttemptSettings } from '../db/db';
import { createSession, isAnswered, statsByTest } from '../quiz/engine';
import { StatsLine } from './TestsPage';

const settingsKey = (testId: number) => `settings:${testId}`;

/** Last choice for this test, or the test defaults (feedback mode falls back to the last global choice). */
export async function rememberedSettings(test: TestDto): Promise<AttemptSettings> {
  const saved = await getKv<AttemptSettings | null>(settingsKey(test.id), null);
  if (saved) return saved;
  const mode = await getKv<AttemptSettings['feedbackMode']>('lastFeedbackMode', 'immediate');
  return { shuffleQuestions: test.settings.shuffleQuestions, shuffleOptions: test.settings.shuffleOptions, feedbackMode: mode };
}

/** Starts a fresh attempt (replacing any paused one) and returns its run URL. */
export async function startAttempt(test: TestDto, settings: AttemptSettings, userId: string) {
  await setKv(settingsKey(test.id), settings);
  await setKv('lastFeedbackMode', settings.feedbackMode);
  await db.inProgress.put(createSession(test, settings, userId));
  return `/tests/${test.id}/run`;
}

export function TestStartPage() {
  const { t } = useTranslation();
  const { testId } = useParams();
  const id = Number(testId);
  const { user } = useAuth();
  const navigate = useNavigate();
  // undefined = loading, null = not in the local catalog
  const test = useLiveQuery(async () => (await db.tests.get(id)) ?? null, [id]);
  const paused = useLiveQuery(() => db.inProgress.get(`${user!.id}:${id}`), [user?.id, id]);
  const stats = useLiveQuery(async () => statsByTest(await db.attempts.where({ userId: user!.id, testId: id }).toArray()).get(id), [user?.id, id]);
  const [settings, setSettings] = useState<AttemptSettings | null>(null);

  useEffect(() => {
    if (test) void rememberedSettings(test).then(setSettings);
  }, [test]);

  if (test === null) {
    return (
      <div className="empty">
        {t('test.notFound')} <Link to="/">{t('common.backToTests')}</Link>
      </div>
    );
  }
  if (!test || !settings) return <Spinner />;

  const start = async () => navigate(await startAttempt(test, settings, user!.id));
  const answered = paused ? paused.items.filter(isAnswered).length : 0;

  return (
    <div>
      <Link to="/" className="small">
        ← {t('common.backToTests')}
      </Link>
      <h1 style={{ marginTop: 8 }}>{test.title}</h1>
      {test.description && <p className="pre">{test.description}</p>}
      <p className="row-between">
        <StatsLine stats={stats} />
        <span className="small muted">{t('tests.questions', { count: test.questions.length })}</span>
      </p>

      {paused && (
        <div className="card">
          <p>{t('test.pausedInfo', { answered, total: paused.items.length })}</p>
          <div className="row">
            <Link className="btn primary" to={`/tests/${test.id}/run`}>
              {t('test.resume')}
            </Link>
            <button className="btn" onClick={start}>
              {t('test.startOver')}
            </button>
          </div>
        </div>
      )}

      <div className="card stack">
        <h3>{t('test.settings')}</h3>
        <label className="check">
          <input
            type="checkbox"
            checked={settings.shuffleQuestions}
            onChange={(e) => setSettings({ ...settings, shuffleQuestions: e.target.checked })}
          />
          {t('test.shuffleQuestions')}
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={settings.shuffleOptions}
            onChange={(e) => setSettings({ ...settings, shuffleOptions: e.target.checked })}
          />
          {t('test.shuffleOptions')}
        </label>
        <div>
          <div className="small muted" style={{ marginBottom: 4 }}>
            {t('test.feedbackMode')}
          </div>
          <label className="check">
            <input
              type="radio"
              name="mode"
              checked={settings.feedbackMode === 'immediate'}
              onChange={() => setSettings({ ...settings, feedbackMode: 'immediate' })}
            />
            <span>
              {t('test.modeImmediate')} <span className="small muted">— {t('test.modeImmediateHint')}</span>
            </span>
          </label>
          <label className="check">
            <input type="radio" name="mode" checked={settings.feedbackMode === 'end'} onChange={() => setSettings({ ...settings, feedbackMode: 'end' })} />
            <span>
              {t('test.modeEnd')} <span className="small muted">— {t('test.modeEndHint')}</span>
            </span>
          </label>
        </div>
        {!paused && (
          <button className="btn primary block" onClick={start}>
            {t('test.start')}
          </button>
        )}
      </div>
    </div>
  );
}
