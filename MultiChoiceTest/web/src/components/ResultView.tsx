import { useTranslation } from 'react-i18next';
import type { AttemptAnswer } from '../api/types';
import { OptionList } from './OptionList';

interface Props {
  scorePercent: number;
  correct: number;
  total: number;
  answers?: AttemptAnswer[];
  meta?: React.ReactNode;
}

/** Option texts in display order, one per line. */
const textsOf = (a: AttemptAnswer, numbers: number[]) => (
  <span className="stack" style={{ gap: 0 }}>
    {a.options
      .filter((o) => numbers.includes(o.number))
      .map((o) => (
        <span key={o.number} className="pre">
          {o.text}
        </span>
      ))}
  </span>
);

export function ResultView({ scorePercent, correct, total, answers, meta }: Props) {
  const { t } = useTranslation();
  const tone = scorePercent >= 80 ? 'good' : scorePercent >= 50 ? 'warn' : 'bad';

  return (
    <div>
      <div className="card row" style={{ gap: 16 }}>
        <div className="score-big" style={{ color: `var(--${tone === 'warn' ? 'warn' : tone})` }}>
          {scorePercent}%
        </div>
        <div className="grow">
          <div>{t('result.correctOf', { correct, total })}</div>
          {meta}
        </div>
      </div>

      {answers && (
        <>
          <h2>{t('result.questions')}</h2>
          {answers.map((a, i) => (
            <div key={`${a.questionId}-${i}`} className={`card result-item ${a.isCorrect ? 'good' : 'bad'}`}>
              <div className="row-between" style={{ marginBottom: 8 }}>
                <span className="small muted">
                  {i + 1}. {a.type === 'multiple' ? t('run.multipleHint') : t('run.singleHint')}
                </span>
                {a.isCorrect ? (
                  <span className="badge good">{t('run.correct')}</span>
                ) : a.shownAnswer ? (
                  <span className="badge warn">{t('run.answerShown')}</span>
                ) : (
                  <span className="badge bad">{a.selected.length ? t('run.wrong') : t('result.noAnswer')}</span>
                )}
              </div>
              <div className="question-text">{a.text}</div>
              <details>
                <summary className="small muted">{t('result.showOptions')}</summary>
                <div style={{ marginTop: 8 }}>
                  <OptionList type={a.type} options={a.options} selected={a.selected} correct={a.correct} reveal disabled />
                </div>
              </details>
              <div className="stack" style={{ gap: 2, marginTop: 8 }}>
                <div className="answer-line">
                  <span className="label">{t('result.yourAnswer')}:</span>
                  {a.selected.length ? textsOf(a, a.selected) : <span>—</span>}
                </div>
                {!a.isCorrect && (
                  <div className="answer-line">
                    <span className="label">{t('result.correctAnswer')}:</span>
                    <span style={{ color: 'var(--good)' }}>{textsOf(a, a.correct)}</span>
                  </div>
                )}
                {a.explanation && <div className="small muted pre" style={{ marginTop: 4 }}>{a.explanation}</div>}
              </div>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
