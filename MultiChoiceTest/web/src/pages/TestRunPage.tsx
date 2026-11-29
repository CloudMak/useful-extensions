import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router';
import { useAuth } from '../auth/AuthContext';
import { Spinner } from '../components/Layout';
import { OptionList } from '../components/OptionList';
import { db, type InProgressAttempt } from '../db/db';
import {
  finish,
  goTo,
  isAnswered,
  isCorrect,
  isLocked,
  questionOf,
  selectSingle,
  showAnswer,
  showsFeedback,
  submitMultiple,
  toggleMultiple,
} from '../quiz/engine';
import { flushPending, queueAttempt } from '../sync/sync';

export function TestRunPage() {
  const { t } = useTranslation();
  const { testId } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();
  const key = `${user!.id}:${Number(testId)}`;
  const [session, setSession] = useState<InProgressAttempt | null | undefined>(undefined);
  const [finishing, setFinishing] = useState(false);

  useEffect(() => {
    void db.inProgress.get(key).then((s) => setSession(s ?? null));
  }, [key]);

  /** Every change is persisted immediately, so the attempt survives closing the app. */
  const apply = useCallback((next: InProgressAttempt) => {
    setSession(next);
    void db.inProgress.put(next);
  }, []);

  if (session === undefined) return <Spinner />;
  if (session === null) {
    return (
      <div className="empty">
        {t('run.noAttempt')} <Link to={`/tests/${testId}`}>{t('run.toStart')}</Link>
      </div>
    );
  }

  const index = session.current;
  const item = session.items[index];
  const question = questionOf(session, item);
  const locked = isLocked(item, session.settings);
  const reveal = showsFeedback(item, session.settings);
  const isLast = index === session.items.length - 1;
  const byNumber = new Map(question.options.map((o) => [o.number, o]));
  const options = item.optionOrder.map((n) => byNumber.get(n)!).filter(Boolean);
  const right = isCorrect(item.selected, question.correct, item.shownAnswer);
  const answeredCount = session.items.filter(isAnswered).length;

  const pick = (n: number) => apply(question.type === 'single' ? selectSingle(session, index, n) : toggleMultiple(session, index, n));

  const submit = () => {
    const next = submitMultiple(session, index);
    // In "at the end" mode Submit just confirms and moves on.
    apply(session.settings.feedbackMode === 'end' && !isLast ? goTo(next, index + 1) : next);
  };

  const complete = async () => {
    const unanswered = session.items.length - answeredCount;
    if (unanswered > 0 && !window.confirm(t('run.confirmFinish', { count: unanswered }))) return;
    setFinishing(true);
    const payload = finish(session);
    await queueAttempt(user!.id, payload, session.key);
    void flushPending(user!.id);
    navigate(`/result/${payload.id}`, { replace: true });
  };

  return (
    <div>
      <div className="row-between">
        <Link to="/" className="small">
          ← {t('run.pause')}
        </Link>
        <span className="small muted">{session.testTitle}</span>
      </div>
      <div className="row-between" style={{ marginTop: 8 }}>
        <strong>
          {index + 1} / {session.items.length}
        </strong>
        <span className="small muted">
          {question.type === 'multiple' ? t('run.multipleHint') : t('run.singleHint')}
        </span>
      </div>
      <div className="progress" aria-hidden="true">
        <div style={{ width: `${(answeredCount / session.items.length) * 100}%` }} />
      </div>

      <div className="card">
        <div className="question-text">{question.text}</div>
        <OptionList
          type={question.type}
          options={options}
          selected={item.selected}
          correct={question.correct}
          reveal={reveal}
          disabled={locked}
          onPick={pick}
        />

        {reveal && (
          <div className={`feedback ${right ? 'good' : 'bad'}`}>
            <strong>{item.shownAnswer ? t('run.answerShown') : right ? t('run.correct') : t('run.wrong')}</strong>
            {question.explanation && <div className="pre">{question.explanation}</div>}
          </div>
        )}

        <div className="row" style={{ marginTop: 14 }}>
          {question.type === 'multiple' && !locked && (
            <button className="btn primary" onClick={submit} disabled={item.selected.length === 0}>
              {t('run.submit')}
            </button>
          )}
          {!locked && (
            <button className="btn" onClick={() => apply(showAnswer(session, index))}>
              {t('run.showAnswer')}
            </button>
          )}
        </div>
      </div>

      <div className="quiz-nav">
        <button className="btn" disabled={index === 0} onClick={() => apply(goTo(session, index - 1))}>
          ← {t('run.back')}
        </button>
        {isLast ? (
          <button className="btn primary" disabled={finishing} onClick={complete}>
            {t('run.finish')}
          </button>
        ) : (
          <button className="btn primary" onClick={() => apply(goTo(session, index + 1))}>
            {t('run.next')} →
          </button>
        )}
      </div>
      {!isLast && answeredCount === session.items.length && (
        <button className="btn block" style={{ marginTop: 8 }} disabled={finishing} onClick={complete}>
          {t('run.finish')}
        </button>
      )}
    </div>
  );
}
