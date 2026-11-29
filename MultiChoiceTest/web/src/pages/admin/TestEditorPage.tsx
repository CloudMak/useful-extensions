import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router';
import { api, download } from '../../api/client';
import type { AdminOption, AdminQuestion, AdminTest, QuestionType } from '../../api/types';
import { ErrorBox } from '../../components/ErrorBox';
import { Spinner } from '../../components/Layout';
import { moved, useGroups } from './ContentPage';

interface QuestionDraft {
  id: number | null;
  key: string;
  type: QuestionType;
  text: string;
  explanation: string;
  options: AdminOption[];
}

const emptyDraft = (): QuestionDraft => ({
  id: null,
  key: '',
  type: 'single',
  text: '',
  explanation: '',
  options: [
    { number: 1, text: '', isCorrect: true },
    { number: 2, text: '', isCorrect: false },
  ],
});

const toDraft = (q: AdminQuestion): QuestionDraft => ({
  id: q.id,
  key: q.key,
  type: q.type,
  text: q.text,
  explanation: q.explanation ?? '',
  options: q.options.map((o) => ({ ...o })),
});

function QuestionEditor({ testId, initial, onDone }: { testId: number; initial: QuestionDraft; onDone: () => void }) {
  const { t } = useTranslation();
  const [d, setD] = useState<QuestionDraft>(initial);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const setOption = (i: number, change: Partial<AdminOption>) =>
    setD((prev) => {
      let options = prev.options.map((o, k) => (k === i ? { ...o, ...change } : o));
      // A single-choice question has exactly one correct option.
      if (change.isCorrect && prev.type === 'single') options = options.map((o, k) => ({ ...o, isCorrect: k === i }));
      return { ...prev, options };
    });

  const moveOption = (i: number, delta: number) =>
    setD((prev) => {
      const j = i + delta;
      if (j < 0 || j >= prev.options.length) return prev;
      const options = prev.options.slice();
      [options[i], options[j]] = [options[j], options[i]];
      return { ...prev, options };
    });

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    // Option numbers follow the order shown in the editor.
    const body = {
      key: d.key.trim(),
      type: d.type,
      text: d.text,
      explanation: d.explanation.trim() ? d.explanation : null,
      options: d.options.map((o, i) => ({ number: i + 1, text: o.text, isCorrect: o.isCorrect })),
    };
    try {
      if (d.id === null) await api(`/api/admin/tests/${testId}/questions`, { method: 'POST', json: body });
      else await api(`/api/admin/questions/${d.id}`, { method: 'PUT', json: body });
      onDone();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card stack" onSubmit={save} style={{ borderColor: 'var(--primary)' }}>
      <h3>{d.id === null ? t('admin.newQuestion') : t('admin.editQuestion')}</h3>
      <div className="row">
        <label className="field grow">
          {t('admin.questionKey')}
          <input value={d.key} onChange={(e) => setD({ ...d, key: e.target.value })} required />
        </label>
        <label className="field">
          {t('admin.type')}
          <select
            value={d.type}
            onChange={(e) => {
              const type = e.target.value as QuestionType;
              let options = d.options;
              if (type === 'single') {
                const first = options.findIndex((o) => o.isCorrect);
                options = options.map((o, i) => ({ ...o, isCorrect: i === (first < 0 ? 0 : first) }));
              }
              setD({ ...d, type, options });
            }}
          >
            <option value="single">{t('admin.single')}</option>
            <option value="multiple">{t('admin.multiple')}</option>
          </select>
        </label>
      </div>
      <label className="field">
        {t('admin.questionText')}
        <textarea value={d.text} onChange={(e) => setD({ ...d, text: e.target.value })} required />
      </label>

      <div className="stack" style={{ gap: 6 }}>
        <div className="small muted">{t('admin.optionsHint')}</div>
        {d.options.map((o, i) => (
          <div key={i} className="option-edit">
            <input
              type={d.type === 'single' ? 'radio' : 'checkbox'}
              name="correct"
              checked={o.isCorrect}
              title={t('admin.correctOption')}
              onChange={(e) => setOption(i, { isCorrect: d.type === 'single' ? true : e.target.checked })}
              style={{ width: 20, height: 20 }}
            />
            <input value={o.text} onChange={(e) => setOption(i, { text: e.target.value })} placeholder={`${i + 1}`} required />
            <div className="row" style={{ gap: 2, flexWrap: 'nowrap' }}>
              <button type="button" className="btn small icon" disabled={i === 0} onClick={() => moveOption(i, -1)}>↑</button>
              <button type="button" className="btn small icon" disabled={i === d.options.length - 1} onClick={() => moveOption(i, 1)}>↓</button>
              <button type="button" className="btn small icon danger" disabled={d.options.length <= 2}
                onClick={() => setD({ ...d, options: d.options.filter((_, k) => k !== i) })}>✕</button>
            </div>
          </div>
        ))}
        <div>
          <button type="button" className="btn small" disabled={d.options.length >= 10}
            onClick={() => setD({ ...d, options: [...d.options, { number: d.options.length + 1, text: '', isCorrect: false }] })}>
            + {t('admin.addOption')}
          </button>
        </div>
      </div>

      <label className="field">
        {t('admin.explanation')}
        <textarea value={d.explanation} onChange={(e) => setD({ ...d, explanation: e.target.value })} />
      </label>
      <ErrorBox error={error} />
      <div className="row">
        <button className="btn primary" disabled={busy}>{t('common.save')}</button>
        <button type="button" className="btn" onClick={onDone}>{t('common.cancel')}</button>
      </div>
    </form>
  );
}

export function TestEditorPage() {
  const { t } = useTranslation();
  const { id } = useParams();
  const testId = Number(id);
  const qc = useQueryClient();
  const navigate = useNavigate();
  const groups = useGroups();
  const test = useQuery({ queryKey: ['admin-test', testId], queryFn: () => api<AdminTest>(`/api/admin/tests/${testId}`) });
  const [meta, setMeta] = useState<AdminTest | null>(null);
  const [editing, setEditing] = useState<QuestionDraft | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (test.data) setMeta(test.data);
  }, [test.data]);

  const reload = async () => {
    await qc.invalidateQueries({ queryKey: ['admin-test', testId] });
    await qc.invalidateQueries({ queryKey: ['admin-groups'] });
  };

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    setSaved(false);
    try {
      await fn();
      await reload();
      return true;
    } catch (e) {
      setError(e);
      return false;
    }
  };

  if (test.isLoading || !meta) return test.error ? <ErrorBox error={test.error} /> : <Spinner />;
  const questions = test.data!.questions;

  const saveMeta = async (e: FormEvent) => {
    e.preventDefault();
    const ok = await act(() =>
      api(`/api/admin/tests/${testId}`, {
        method: 'PUT',
        json: {
          groupId: meta.groupId,
          key: meta.key,
          title: meta.title,
          description: meta.description,
          shuffleQuestions: meta.shuffleQuestions,
          shuffleOptions: meta.shuffleOptions,
          isPublished: meta.isPublished,
        },
      }),
    );
    setSaved(ok);
  };

  const deleteTest = async () => {
    if (!window.confirm(t('admin.confirmDeleteTest', { title: meta.title }))) return;
    if (await act(() => api(`/api/admin/tests/${testId}`, { method: 'DELETE' }))) navigate('/admin');
  };

  return (
    <div>
      <Link to="/admin" className="small">← {t('admin.content')}</Link>
      <div className="row-between" style={{ marginTop: 8 }}>
        <h1 style={{ margin: 0 }}>{test.data!.title}</h1>
        <div className="row">
          <button className="btn small" onClick={() => act(() => download(`/api/admin/tests/${testId}/export`, `${meta.key}.json`))}>
            {t('admin.exportJson')}
          </button>
          <button className="btn small danger" onClick={deleteTest}>{t('common.delete')}</button>
        </div>
      </div>
      <ErrorBox error={error} />
      {saved && <div className="alert good" style={{ marginTop: 12 }}>{t('settings.saved')}</div>}

      <form className="card stack" onSubmit={saveMeta} style={{ marginTop: 12 }}>
        <div className="row">
          <label className="field grow">
            {t('admin.testTitle')}
            <input value={meta.title} onChange={(e) => setMeta({ ...meta, title: e.target.value })} required />
          </label>
          <label className="field">
            {t('admin.testKey')}
            <input value={meta.key} onChange={(e) => setMeta({ ...meta, key: e.target.value.toLowerCase() })} pattern="[a-z0-9\-]+" required />
          </label>
          <label className="field">
            {t('admin.group')}
            <select value={meta.groupId} onChange={(e) => setMeta({ ...meta, groupId: Number(e.target.value) })}>
              {groups.data?.map((g) => (
                <option key={g.id} value={g.id}>{g.title}</option>
              ))}
            </select>
          </label>
        </div>
        <label className="field">
          {t('admin.description')}
          <textarea value={meta.description} onChange={(e) => setMeta({ ...meta, description: e.target.value })} />
        </label>
        <div className="row" style={{ gap: 16 }}>
          <label className="check">
            <input type="checkbox" checked={meta.shuffleQuestions} onChange={(e) => setMeta({ ...meta, shuffleQuestions: e.target.checked })} />
            {t('test.shuffleQuestions')}
          </label>
          <label className="check">
            <input type="checkbox" checked={meta.shuffleOptions} onChange={(e) => setMeta({ ...meta, shuffleOptions: e.target.checked })} />
            {t('test.shuffleOptions')}
          </label>
          <label className="check">
            <input type="checkbox" checked={meta.isPublished} onChange={(e) => setMeta({ ...meta, isPublished: e.target.checked })} />
            {t('admin.published')}
          </label>
        </div>
        <div>
          <button className="btn primary">{t('common.save')}</button>
        </div>
      </form>

      <div className="row-between">
        <h2>{t('admin.questionsCount', { count: questions.length })}</h2>
        {!editing && (
          <button className="btn small primary" onClick={() => setEditing(emptyDraft())}>+ {t('admin.newQuestion')}</button>
        )}
      </div>

      {editing?.id === null && (
        <QuestionEditor testId={testId} initial={editing} onDone={() => { setEditing(null); void reload(); }} />
      )}

      {questions.map((q, i) =>
        editing?.id === q.id ? (
          <QuestionEditor key={q.id} testId={testId} initial={editing} onDone={() => { setEditing(null); void reload(); }} />
        ) : (
          <div key={q.id} className="card">
            <div className="row-between">
              <span className="small muted">
                {i + 1}. <span className="mono">{q.key}</span> · {q.type === 'multiple' ? t('admin.multiple') : t('admin.single')}
              </span>
              <div className="row" style={{ gap: 4 }}>
                <button className="btn small icon" disabled={i === 0}
                  onClick={() => act(() => api(`/api/admin/tests/${testId}/questions/reorder`, { method: 'POST', json: { ids: moved(questions, i, -1) } }))}>↑</button>
                <button className="btn small icon" disabled={i === questions.length - 1}
                  onClick={() => act(() => api(`/api/admin/tests/${testId}/questions/reorder`, { method: 'POST', json: { ids: moved(questions, i, 1) } }))}>↓</button>
                <button className="btn small" disabled={!!editing} onClick={() => setEditing(toDraft(q))}>{t('common.edit')}</button>
                <button className="btn small danger" onClick={() => {
                  if (window.confirm(t('admin.confirmDeleteQuestion', { key: q.key }))) void act(() => api(`/api/admin/questions/${q.id}`, { method: 'DELETE' }));
                }}>{t('common.delete')}</button>
              </div>
            </div>
            <div className="pre" style={{ margin: '6px 0' }}>{q.text}</div>
            <ol className="small" style={{ margin: 0, paddingLeft: 20 }}>
              {q.options.map((o) => (
                <li key={o.number} style={{ color: o.isCorrect ? 'var(--good)' : undefined, fontWeight: o.isCorrect ? 600 : undefined }}>
                  {o.text}
                </li>
              ))}
            </ol>
            {q.explanation && <div className="small muted pre" style={{ marginTop: 6 }}>{q.explanation}</div>}
          </div>
        ),
      )}
    </div>
  );
}
