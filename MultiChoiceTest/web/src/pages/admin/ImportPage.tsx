import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';
import { api, ApiError } from '../../api/client';
import type { ImportPreview } from '../../api/types';
import { ErrorBox } from '../../components/ErrorBox';
import { Spinner } from '../../components/Layout';
import { useGroups } from './ContentPage';

function KeyList({ label, keys, tone }: { label: string; keys: string[]; tone?: string }) {
  if (keys.length === 0) return <div className="small muted">{label}: 0</div>;
  return (
    <details>
      <summary>
        {label}: <span className={`badge ${tone ?? ''}`}>{keys.length}</span>
      </summary>
      <div className="small mono" style={{ padding: '4px 0 4px 16px' }}>{keys.join(', ')}</div>
    </details>
  );
}

export function ImportPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const groups = useGroups();
  const [params] = useSearchParams();
  const [groupId, setGroupId] = useState<number | null>(params.get('group') ? Number(params.get('group')) : null);
  const [fileName, setFileName] = useState('');
  const [json, setJson] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [result, setResult] = useState<ImportPreview | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (groups.isLoading) return <Spinner />;
  const gid = groupId ?? groups.data?.[0]?.id ?? null;

  const runPreview = async (text: string, group: number | null) => {
    setPreview(null);
    setResult(null);
    setError(null);
    if (group === null) return;
    setBusy(true);
    try {
      setPreview(await api<ImportPreview>('/api/admin/import/preview', { method: 'POST', json: { groupId: group, json: text } }));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    const text = await file.text();
    setFileName(file.name);
    setJson(text);
    await runPreview(text, gid);
  };

  const confirm = async () => {
    if (!json || gid === null) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await api<ImportPreview>('/api/admin/import/apply', { method: 'POST', json: { groupId: gid, json } }));
      setPreview(null);
      setJson(null);
      setFileName('');
      await qc.invalidateQueries();
    } catch (e) {
      if (e instanceof ApiError && e.status === 400) await runPreview(json, gid);
      else setError(e);
    } finally {
      setBusy(false);
    }
  };

  const plan = preview?.plan;

  return (
    <div>
      <h1>{t('admin.importTitle')}</h1>
      <p className="small muted">{t('admin.importHint')}</p>

      {groups.data?.length === 0 ? (
        <div className="alert warn">
          {t('admin.importNeedsGroup')} <Link to="/admin">{t('admin.content')}</Link>
        </div>
      ) : (
        <div className="card stack">
          <label className="field">
            1. {t('admin.group')}
            <select
              value={gid ?? ''}
              onChange={(e) => {
                const g = Number(e.target.value);
                setGroupId(g);
                if (json) void runPreview(json, g);
              }}
            >
              {groups.data?.map((g) => (
                <option key={g.id} value={g.id}>{g.title}</option>
              ))}
            </select>
          </label>
          <label className="field">
            2. {t('admin.file')}
            <input type="file" accept=".json,application/json" onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = ''; }} />
            {fileName && <span className="small mono">{fileName}</span>}
          </label>
        </div>
      )}

      <ErrorBox error={error} />
      {busy && <Spinner />}

      {result?.plan && (
        <div className="alert good">
          {result.plan.isNew ? t('admin.importCreated', { title: result.plan.title }) : t('admin.importUpdated', { title: result.plan.title })}{' '}
          <Link to={`/admin/tests/${result.plan.testId}`}>{t('admin.openTest')}</Link>
        </div>
      )}

      {preview && !preview.valid && (
        <div className="alert error">
          {t('admin.importInvalid', { count: preview.errors.length })}
          <ul className="mono">
            {preview.errors.map((e, i) => <li key={i}>{e}</li>)}
          </ul>
        </div>
      )}

      {preview && preview.warnings.length > 0 && (
        <div className="alert warn">
          {t('admin.importWarnings', { count: preview.warnings.length })}
          <ul className="mono">
            {preview.warnings.slice(0, 50).map((w, i) => <li key={i}>{w}</li>)}
            {preview.warnings.length > 50 && <li>… +{preview.warnings.length - 50}</li>}
          </ul>
        </div>
      )}

      {plan && preview?.valid && (
        <div className="card stack">
          <h3>3. {t('admin.preview')}</h3>
          <div>
            <span className={`badge ${plan.isNew ? 'good' : 'primary'}`}>{plan.isNew ? t('admin.newTestBadge') : t('admin.updateBadge')}</span>{' '}
            <b>{plan.title}</b> <span className="small mono">({plan.key})</span>
          </div>
          {!plan.isNew && plan.testChanged && <div className="small">{t('admin.testFieldsChanged')}</div>}
          <KeyList label={t('admin.willCreate')} keys={plan.created} tone="good" />
          <KeyList label={t('admin.willUpdate')} keys={plan.updated} tone="primary" />
          <KeyList label={t('admin.willRemove')} keys={plan.removed} tone="bad" />
          <KeyList label={t('admin.unchanged')} keys={plan.unchanged} />
          <div className="row">
            <button className="btn primary" onClick={confirm} disabled={busy}>{t('admin.confirmImport')}</button>
            <button className="btn" onClick={() => { setPreview(null); setJson(null); setFileName(''); }}>{t('common.cancel')}</button>
          </div>
          {plan.isNew && <div className="small muted">{t('admin.importDraftNote')}</div>}
        </div>
      )}
    </div>
  );
}
