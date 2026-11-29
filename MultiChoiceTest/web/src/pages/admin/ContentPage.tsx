import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router';
import { api, download } from '../../api/client';
import type { AdminGroup } from '../../api/types';
import { ErrorBox } from '../../components/ErrorBox';
import { Spinner } from '../../components/Layout';

export const useGroups = () => useQuery({ queryKey: ['admin-groups'], queryFn: () => api<AdminGroup[]>('/api/admin/groups') });

/** Returns ids with item `index` moved by `delta` (for up/down buttons). */
export function moved<T extends { id: number }>(items: T[], index: number, delta: number): number[] {
  const ids = items.map((x) => x.id);
  const j = index + delta;
  if (j < 0 || j >= ids.length) return ids;
  [ids[index], ids[j]] = [ids[j], ids[index]];
  return ids;
}

function NewTestForm({ groupId }: { groupId: number }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [key, setKey] = useState('');
  const [title, setTitle] = useState('');
  const create = useMutation({
    mutationFn: () => api<{ id: number }>(`/api/admin/groups/${groupId}/tests`, { method: 'POST', json: { key, title } }),
    onSuccess: (r) => navigate(`/admin/tests/${r.id}`),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };
  return (
    <form className="stack" onSubmit={submit} style={{ marginTop: 8 }}>
      <div className="row">
        <input className="grow" style={{ width: 'auto' }} placeholder={t('admin.testKey')} value={key} onChange={(e) => setKey(e.target.value.toLowerCase())} pattern="[a-z0-9\-]+" required />
        <input className="grow" style={{ width: 'auto' }} placeholder={t('admin.testTitle')} value={title} onChange={(e) => setTitle(e.target.value)} required />
        <button className="btn small primary" disabled={create.isPending}>
          {t('common.create')}
        </button>
      </div>
      <ErrorBox error={create.error} />
    </form>
  );
}

export function ContentPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const groups = useGroups();
  const [newGroup, setNewGroup] = useState('');
  const [addingTestTo, setAddingTestTo] = useState<number | null>(null);
  const [error, setError] = useState<unknown>(null);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e);
    }
    await qc.invalidateQueries({ queryKey: ['admin-groups'] });
  };

  if (groups.isLoading) return <Spinner />;
  if (groups.error) return <ErrorBox error={groups.error} />;
  const list = groups.data ?? [];

  const createGroup = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      await api('/api/admin/groups', { method: 'POST', json: { title: newGroup } });
      setNewGroup('');
    });
  };

  return (
    <div>
      <div className="row-between">
        <h1 style={{ margin: 0 }}>{t('admin.content')}</h1>
        <div className="row">
          <Link className="btn small" to="/admin/import">
            {t('admin.import')}
          </Link>
          <button className="btn small" onClick={() => act(() => download('/api/admin/export', 'quiztrainer-export.zip'))}>
            {t('admin.exportAll')}
          </button>
        </div>
      </div>
      <ErrorBox error={error} />

      <form className="row card" onSubmit={createGroup} style={{ marginTop: 12 }}>
        <input className="grow" style={{ width: 'auto' }} placeholder={t('admin.newGroup')} value={newGroup} onChange={(e) => setNewGroup(e.target.value)} required />
        <button className="btn primary">{t('admin.addGroup')}</button>
      </form>

      {list.length === 0 && <div className="empty">{t('admin.noGroups')}</div>}

      {list.map((g, gi) => (
        <div key={g.id} className="card">
          <div className="row-between">
            <h3 className="grow">{g.title}</h3>
            <div className="row" style={{ gap: 4 }}>
              <button className="btn small icon" title={t('common.up')} disabled={gi === 0}
                onClick={() => act(() => api('/api/admin/groups/reorder', { method: 'POST', json: { ids: moved(list, gi, -1) } }))}>↑</button>
              <button className="btn small icon" title={t('common.down')} disabled={gi === list.length - 1}
                onClick={() => act(() => api('/api/admin/groups/reorder', { method: 'POST', json: { ids: moved(list, gi, 1) } }))}>↓</button>
              <button className="btn small" onClick={() => {
                const title = window.prompt(t('admin.renameGroup'), g.title);
                if (title) void act(() => api(`/api/admin/groups/${g.id}`, { method: 'PUT', json: { title } }));
              }}>{t('common.rename')}</button>
              <Link className="btn small" to={`/admin/import?group=${g.id}`}>{t('admin.import')}</Link>
              <button className="btn small" onClick={() => act(() => download(`/api/admin/groups/${g.id}/export`, `${g.title}.zip`))}>
                {t('admin.exportZip')}
              </button>
              <button className="btn small danger" onClick={() => {
                if (window.confirm(t('admin.confirmDeleteGroup', { title: g.title }))) void act(() => api(`/api/admin/groups/${g.id}`, { method: 'DELETE' }));
              }}>{t('common.delete')}</button>
            </div>
          </div>

          <div style={{ marginTop: 8 }}>
            {g.tests.length === 0 && <div className="small muted">{t('admin.noTests')}</div>}
            {g.tests.map((test, ti) => (
              <div key={test.id} className="list-row">
                <div className="grow">
                  <Link to={`/admin/tests/${test.id}`}>{test.title}</Link>
                  <div className="small muted">
                    <span className="mono">{test.key}</span> · {t('tests.questions', { count: test.questionCount })}
                  </div>
                </div>
                <span className={`badge ${test.isPublished ? 'good' : ''}`}>{test.isPublished ? t('admin.published') : t('admin.draft')}</span>
                <button className="btn small icon" disabled={ti === 0}
                  onClick={() => act(() => api(`/api/admin/groups/${g.id}/tests/reorder`, { method: 'POST', json: { ids: moved(g.tests, ti, -1) } }))}>↑</button>
                <button className="btn small icon" disabled={ti === g.tests.length - 1}
                  onClick={() => act(() => api(`/api/admin/groups/${g.id}/tests/reorder`, { method: 'POST', json: { ids: moved(g.tests, ti, 1) } }))}>↓</button>
              </div>
            ))}
          </div>
          {addingTestTo === g.id ? (
            <NewTestForm groupId={g.id} />
          ) : (
            <button className="btn small" style={{ marginTop: 8 }} onClick={() => setAddingTestTo(g.id)}>
              + {t('admin.newTest')}
            </button>
          )}
        </div>
      ))}
    </div>
  );
}
