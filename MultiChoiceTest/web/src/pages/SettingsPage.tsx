import { useLiveQuery } from 'dexie-react-hooks';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { api, isNetworkError } from '../api/client';
import type { User } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { ErrorBox } from '../components/ErrorBox';
import { db } from '../db/db';
import { applyLanguage, getLanguageChoice, type Lang } from '../i18n';
import { useOnline } from '../sync/connectivity';
import { flushPending, syncCatalog, syncHistory } from '../sync/sync';
import { formatDate } from './HistoryPages';

/** Language selector. Saves the choice locally and, when signed in, in the profile. */
export function LanguageSwitch({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation();
  const { user, setUser } = useAuth();
  const [choice, setChoice] = useState<Lang | ''>(getLanguageChoice() ?? '');

  const change = async (value: Lang | '') => {
    setChoice(value);
    applyLanguage(value || null);
    if (user) {
      try {
        setUser(await api<User>('/api/auth/me', { method: 'PUT', json: { language: value } }));
      } catch {
        /* offline: the local choice still applies */
      }
    }
  };

  return (
    <label className={compact ? 'row small muted' : 'field'}>
      {t('settings.language')}
      <select value={choice} onChange={(e) => change(e.target.value as Lang | '')} style={compact ? { width: 'auto' } : undefined}>
        <option value="">{t('settings.languageAuto')}</option>
        <option value="en">English</option>
        <option value="ru">Русский</option>
      </select>
    </label>
  );
}

export function SettingsPage() {
  const { t, i18n } = useTranslation();
  const { user, logout, setUser } = useAuth();
  const navigate = useNavigate();
  const online = useOnline();
  const pending = useLiveQuery(() => db.pending.where('userId').equals(user!.id).count(), [user?.id], 0);
  const fetchedAt = useLiveQuery(async () => (await db.kv.get('catalogFetchedAt'))?.value as string | undefined);
  const [name, setName] = useState(user?.displayName ?? '');
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [syncing, setSyncing] = useState(false);

  const run = async (action: () => Promise<void>, success: string) => {
    setError(null);
    setMessage(null);
    try {
      await action();
      setMessage(success);
    } catch (e) {
      setError(e);
    }
  };

  const saveName = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => setUser(await api<User>('/api/auth/me', { method: 'PUT', json: { displayName: name } })), t('settings.saved'));
  };

  const changePassword = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await api('/api/auth/change-password', { method: 'POST', json: { currentPassword: current, newPassword: next } });
      setCurrent('');
      setNext('');
      setUser({ ...user!, hasPassword: true });
    }, t('settings.passwordChanged'));
  };

  const syncNow = async () => {
    setSyncing(true);
    await run(async () => {
      if (!(await syncCatalog())) throw new Error(t('errors.network'));
      await flushPending(user!.id);
      await syncHistory(user!.id);
    }, t('settings.synced'));
    setSyncing(false);
  };

  const doLogout = async () => {
    try {
      await logout();
      navigate('/login', { replace: true });
    } catch (e) {
      setError(isNetworkError(e) ? new Error(t('settings.logoutOffline')) : e);
    }
  };

  return (
    <div>
      <h1>{t('settings.title')}</h1>
      {message && <div className="alert good">{message}</div>}
      <ErrorBox error={error} />

      <div className="card stack">
        <LanguageSwitch />
      </div>

      <div className="card stack">
        <h3>{t('settings.sync')}</h3>
        <div className="small muted">
          {online ? t('status.online') : t('status.offline')} · {t('status.unsent', { count: pending })}
          {fetchedAt && (
            <>
              {' '}
              · {t('settings.lastSync')}: {formatDate(fetchedAt, i18n.language)}
            </>
          )}
        </div>
        <div>
          <button className="btn" onClick={syncNow} disabled={syncing}>
            {t('settings.syncNow')}
          </button>
        </div>
      </div>

      <div className="card stack">
        <h3>{t('settings.profile')}</h3>
        <div className="small muted">
          {user?.email} · {user?.roles.join(', ')}
        </div>
        <form className="row" onSubmit={saveName}>
          <input className="grow" style={{ width: 'auto' }} placeholder={t('auth.name')} value={name} onChange={(e) => setName(e.target.value)} />
          <button className="btn" disabled={!online}>
            {t('common.save')}
          </button>
        </form>
      </div>

      <div className="card">
        <form className="stack" onSubmit={changePassword}>
          <h3>{user?.hasPassword ? t('settings.changePassword') : t('settings.setPassword')}</h3>
          {user?.hasPassword && (
            <label className="field">
              {t('settings.currentPassword')}
              <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required />
            </label>
          )}
          <label className="field">
            {t('settings.newPassword')}
            <input type="password" autoComplete="new-password" minLength={8} value={next} onChange={(e) => setNext(e.target.value)} required />
          </label>
          <div>
            <button className="btn" disabled={!online}>
              {t('common.save')}
            </button>
          </div>
        </form>
      </div>

      <button className="btn danger block" onClick={doLogout}>
        {t('settings.logout')}
      </button>
    </div>
  );
}
