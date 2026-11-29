import { useLiveQuery } from 'dexie-react-hooks';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router';
import { api } from '../api/client';
import type { AttemptDetail } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { ErrorBox } from '../components/ErrorBox';
import { Spinner } from '../components/Layout';
import { ResultView } from '../components/ResultView';
import { db, type LocalAttempt } from '../db/db';
import { startAttempt } from './TestStartPage';

export const formatDate = (iso: string, lang: string) =>
  new Date(iso).toLocaleString(lang === 'ru' ? 'ru-RU' : 'en-GB', { dateStyle: 'medium', timeStyle: 'short' });

function AttemptMeta({ a }: { a: LocalAttempt }) {
  const { t, i18n } = useTranslation();
  return (
    <div className="small muted">
      {a.testTitle} · {formatDate(a.finishedAt, i18n.language)} · {a.feedbackMode === 'end' ? t('test.modeEnd') : t('test.modeImmediate')}
      {a.pending && (
        <>
          {' '}
          · <span className="badge primary">{t('history.notSynced')}</span>
        </>
      )}
    </div>
  );
}

/** Loads answers for an attempt from the local cache or, when missing, from the server (and caches them). */
function useAttempt(id: string) {
  const local = useLiveQuery(async () => (await db.attempts.get(id)) ?? null, [id]);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    if (local && !local.answers) {
      api<AttemptDetail>(`/api/attempts/${id}`)
        .then((d) => db.attempts.update(id, { answers: d.answers }))
        .catch(setError);
    }
  }, [id, local]);

  return { attempt: local, error };
}

export function ResultPage() {
  const { t } = useTranslation();
  const { attemptId } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();
  const { attempt, error } = useAttempt(attemptId!);
  const test = useLiveQuery(async () => (attempt ? ((await db.tests.get(attempt.testId)) ?? null) : undefined), [attempt?.testId]);

  if (attempt === undefined) return <Spinner />;
  if (attempt === null) return <div className="empty">{t('history.notFound')}</div>;

  const retry = async () => {
    if (!test) return;
    navigate(
      await startAttempt(
        test,
        { shuffleQuestions: attempt.shuffleQuestions, shuffleOptions: attempt.shuffleOptions, feedbackMode: attempt.feedbackMode },
        user!.id,
      ),
    );
  };

  return (
    <div>
      <h1>{t('result.title')}</h1>
      <ResultView scorePercent={attempt.scorePercent} correct={attempt.correct} total={attempt.total} answers={attempt.answers} meta={<AttemptMeta a={attempt} />} />
      <ErrorBox error={error} />
      <div className="quiz-nav">
        <button className="btn primary" onClick={retry} disabled={!test}>
          {t('result.retry')}
        </button>
        <Link className="btn" to="/">
          {t('common.backToTests')}
        </Link>
      </div>
    </div>
  );
}

export function HistoryPage() {
  const { t, i18n } = useTranslation();
  const { user } = useAuth();
  const attempts = useLiveQuery(
    async () => (await db.attempts.where('userId').equals(user!.id).toArray()).sort((a, b) => b.finishedAt.localeCompare(a.finishedAt)),
    [user?.id],
  );
  const failed = useLiveQuery(() => db.pending.where('userId').equals(user!.id).filter((p) => !!p.lastError).toArray(), [user?.id]);

  if (!attempts) return <Spinner />;

  return (
    <div>
      <h1>{t('history.title')}</h1>
      {failed && failed.length > 0 && (
        <div className="alert warn">
          {t('history.rejected')}
          <ul>
            {failed.map((f) => (
              <li key={f.id}>
                {f.payload.testTitle}: {f.lastError}
              </li>
            ))}
          </ul>
        </div>
      )}
      {attempts.length === 0 ? (
        <div className="empty">{t('history.empty')}</div>
      ) : (
        <div className="card" style={{ padding: '4px 16px' }}>
          {attempts.map((a) => (
            <Link key={a.id} to={`/history/${a.id}`} className="list-row card-link">
              <div className="grow">
                <div>{a.testTitle}</div>
                <div className="small muted">
                  {formatDate(a.finishedAt, i18n.language)} · {a.correct}/{a.total}
                  {a.pending && (
                    <>
                      {' '}
                      · <span className="badge primary">{t('history.notSynced')}</span>
                    </>
                  )}
                </div>
              </div>
              <span className={`badge ${a.scorePercent >= 80 ? 'good' : a.scorePercent >= 50 ? 'warn' : 'bad'}`}>{a.scorePercent}%</span>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

export function AttemptPage() {
  const { t } = useTranslation();
  const { attemptId } = useParams();
  const { attempt, error } = useAttempt(attemptId!);

  if (attempt === undefined) return <Spinner />;
  if (attempt === null) return <div className="empty">{t('history.notFound')}</div>;

  return (
    <div>
      <Link to="/history" className="small">
        ← {t('history.title')}
      </Link>
      <h1 style={{ marginTop: 8 }}>{attempt.testTitle}</h1>
      <ErrorBox error={error} />
      <ResultView scorePercent={attempt.scorePercent} correct={attempt.correct} total={attempt.total} answers={attempt.answers} meta={<AttemptMeta a={attempt} />} />
    </div>
  );
}
