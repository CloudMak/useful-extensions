import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { api } from '../../api/client';
import type { AdminUser } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { ErrorBox } from '../../components/ErrorBox';
import { Spinner } from '../../components/Layout';
import { formatDate } from '../HistoryPages';

export const useUsers = () => useQuery({ queryKey: ['admin-users'], queryFn: () => api<AdminUser[]>('/api/admin/users') });

function RegistrationToggle() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ['admin-settings'], queryFn: () => api<{ registrationEnabled: boolean }>('/api/admin/settings') });
  if (!settings.data) return null;
  return (
    <label className="check card">
      <input
        type="checkbox"
        checked={settings.data.registrationEnabled}
        onChange={async (e) => {
          await api('/api/admin/settings', { method: 'PUT', json: { registrationEnabled: e.target.checked } });
          await qc.invalidateQueries({ queryKey: ['admin-settings'] });
        }}
      />
      {t('admin.registrationEnabled')}
    </label>
  );
}

export function UsersPage() {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const { user: me } = useAuth();
  const users = useUsers();
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);

  const act = async (fn: () => Promise<unknown>, success?: string) => {
    setError(null);
    setMessage(null);
    try {
      await fn();
      if (success) setMessage(success);
    } catch (e) {
      setError(e);
    }
    await qc.invalidateQueries({ queryKey: ['admin-users'] });
  };

  if (users.isLoading) return <Spinner />;

  const setRole = (u: AdminUser, role: string, on: boolean) => {
    const roles = on ? [...new Set([...u.roles, role])] : u.roles.filter((r) => r !== role);
    void act(() => api(`/api/admin/users/${u.id}/roles`, { method: 'PUT', json: { roles } }));
  };

  return (
    <div>
      <h1>{t('admin.users')}</h1>
      <RegistrationToggle />
      <ErrorBox error={error ?? users.error} />
      {message && <div className="alert good">{message}</div>}

      {users.data?.map((u) => (
        <div key={u.id} className="card">
          <div className="row-between">
            <div className="grow">
              <b>{u.displayName || u.email}</b>
              {u.displayName && <span className="small muted"> · {u.email}</span>}
              <div className="small muted">
                {t('admin.registered')} {formatDate(u.createdAt, i18n.language)}
                {u.lastSeenAt && <> · {t('admin.lastSeen')} {formatDate(u.lastSeenAt, i18n.language)}</>}
                {' · '}
                {[u.hasPassword && t('admin.password'), u.hasGoogle && 'Google'].filter(Boolean).join(' + ')}
              </div>
            </div>
            {u.isBlocked && <span className="badge bad">{t('admin.blocked')}</span>}
          </div>
          <div className="row" style={{ marginTop: 8, gap: 14 }}>
            {['Admin', 'Student'].map((role) => (
              <label key={role} className="check">
                <input
                  type="checkbox"
                  checked={u.roles.includes(role)}
                  disabled={role === 'Admin' && u.id === me?.id}
                  onChange={(e) => setRole(u, role, e.target.checked)}
                />
                {role === 'Admin' ? t('admin.roleAdmin') : t('admin.roleStudent')}
              </label>
            ))}
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <Link className="btn small" to={`/admin/results?user=${u.id}`}>
              {t('admin.attemptsCount', { count: u.attemptCount })}
            </Link>
            <button className="btn small" disabled={u.activeSessions === 0}
              onClick={() => act(() => api(`/api/admin/users/${u.id}/revoke-sessions`, { method: 'POST' }), t('admin.sessionsRevoked'))}>
              {t('admin.revokeSessions', { count: u.activeSessions })}
            </button>
            <button className="btn small" onClick={() => {
              const pw = window.prompt(t('admin.newPasswordPrompt', { email: u.email }));
              if (pw) void act(() => api(`/api/admin/users/${u.id}/reset-password`, { method: 'POST', json: { newPassword: pw } }), t('admin.passwordReset'));
            }}>{t('admin.resetPassword')}</button>
            {u.id !== me?.id && (
              <button className={`btn small ${u.isBlocked ? '' : 'danger'}`}
                onClick={() => act(() => api(`/api/admin/users/${u.id}/block`, { method: 'POST', json: { blocked: !u.isBlocked } }))}>
                {u.isBlocked ? t('admin.unblock') : t('admin.block')}
              </button>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
