import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router';
import { api } from '../../api/client';
import type { AttemptDetail, AttemptSummary } from '../../api/types';
import { ErrorBox } from '../../components/ErrorBox';
import { Spinner } from '../../components/Layout';
import { ResultView } from '../../components/ResultView';
import { formatDate } from '../HistoryPages';
import { useGroups } from './ContentPage';
import { useUsers } from './UsersPage';

export function ResultsPage() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const userId = params.get('user') ?? '';
  const testId = params.get('test') ?? '';
  const users = useUsers();
  const groups = useGroups();
  const query = new URLSearchParams();
  if (userId) query.set('userId', userId);
  if (testId) query.set('testId', testId);
  const attempts = useQuery({
    queryKey: ['admin-attempts', userId, testId],
    queryFn: () => api<AttemptSummary[]>(`/api/admin/attempts?${query}`),
  });

  const setFilter = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next, { replace: true });
  };

  return (
    <div>
      <h1>{t('admin.results')}</h1>
      <div className="row card">
        <label className="field grow">
          {t('admin.student')}
          <select value={userId} onChange={(e) => setFilter('user', e.target.value)}>
            <option value="">{t('admin.all')}</option>
            {users.data?.map((u) => (
              <option key={u.id} value={u.id}>{u.displayName ? `${u.displayName} (${u.email})` : u.email}</option>
            ))}
          </select>
        </label>
        <label className="field grow">
          {t('admin.test')}
          <select value={testId} onChange={(e) => setFilter('test', e.target.value)}>
            <option value="">{t('admin.all')}</option>
            {groups.data?.map((g) => (
              <optgroup key={g.id} label={g.title}>
                {g.tests.map((x) => (
                  <option key={x.id} value={x.id}>{x.title}</option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
      </div>

      <ErrorBox error={attempts.error} />
      {attempts.isLoading ? (
        <Spinner />
      ) : attempts.data?.length === 0 ? (
        <div className="empty">{t('history.empty')}</div>
      ) : (
        <div className="card table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('admin.date')}</th>
                <th>{t('admin.student')}</th>
                <th>{t('admin.test')}</th>
                <th>%</th>
              </tr>
            </thead>
            <tbody>
              {attempts.data?.map((a) => (
                <tr key={a.id} className="clickable" onClick={() => navigate(`/admin/results/${a.id}`)}>
                  <td className="small">{formatDate(a.finishedAt, i18n.language)}</td>
                  <td>{a.userName || a.userEmail}</td>
                  <td>{a.testTitle}</td>
                  <td>
                    <b>{a.scorePercent}%</b> <span className="small muted">{a.correct}/{a.total}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function AdminAttemptPage() {
  const { t, i18n } = useTranslation();
  const { id } = useParams();
  const detail = useQuery({ queryKey: ['admin-attempt', id], queryFn: () => api<AttemptDetail>(`/api/admin/attempts/${id}`) });
  if (detail.isLoading) return <Spinner />;
  if (!detail.data) return <ErrorBox error={detail.error} />;
  const s = detail.data.summary;
  return (
    <div>
      <Link to="/admin/results" className="small">← {t('admin.results')}</Link>
      <h1 style={{ marginTop: 8 }}>{s.testTitle}</h1>
      <ResultView
        scorePercent={s.scorePercent}
        correct={s.correct}
        total={s.total}
        answers={detail.data.answers}
        meta={
          <div className="small muted">
            {s.userName || s.userEmail} · {formatDate(s.finishedAt, i18n.language)} · {s.feedbackMode === 'end' ? t('test.modeEnd') : t('test.modeImmediate')}
          </div>
        }
      />
    </div>
  );
}
