import { useQuery } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router';
import { api } from '../api/client';
import type { AuthConfig } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { ErrorBox } from '../components/ErrorBox';
import { LanguageSwitch } from './SettingsPage';

function useAuthConfig() {
  return useQuery({ queryKey: ['auth-config'], queryFn: () => api<AuthConfig>('/api/auth/config'), retry: false });
}

function GoogleButton() {
  const { t } = useTranslation();
  return (
    <a className="btn block google" href="/api/auth/google?returnUrl=%2F">
      <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
        <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
        <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
        <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
        <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
      </svg>
      {t('auth.google')}
    </a>
  );
}

function AuthShell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main>
      <div className="auth-box">
        <div className="row" style={{ justifyContent: 'center', marginBottom: 16 }}>
          <img src="/favicon.svg" alt="" width={44} height={44} style={{ borderRadius: 11 }} />
        </div>
        <h1 style={{ textAlign: 'center' }}>{title}</h1>
        <div className="card stack">{children}</div>
        <div className="row" style={{ justifyContent: 'center', marginTop: 12 }}>
          <LanguageSwitch compact />
        </div>
      </div>
    </main>
  );
}

export function LoginPage() {
  const { t } = useTranslation();
  const { login, status } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const config = useAuthConfig();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (status === 'authenticated') return <Navigate to="/" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email.trim(), password);
      navigate('/', { replace: true });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const urlError = params.get('error');

  return (
    <AuthShell title={t('auth.signInTitle')}>
      {urlError && <div className="alert error">{t(`errors.${urlError}`, { defaultValue: t('errors.unknown') })}</div>}
      {config.isError && <div className="alert warn">{t('auth.offlineLogin')}</div>}
      {config.data?.googleEnabled && (
        <>
          <GoogleButton />
          <div className="divider">{t('auth.or')}</div>
        </>
      )}
      <form className="stack" onSubmit={submit}>
        <label className="field">
          {t('auth.email')}
          <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label className="field">
          {t('auth.password')}
          <input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        <ErrorBox error={error} />
        <button className="btn primary block" disabled={busy}>
          {t('auth.signIn')}
        </button>
      </form>
      {config.data?.registrationEnabled !== false && (
        <p className="small muted" style={{ textAlign: 'center', margin: 0 }}>
          {t('auth.noAccount')} <Link to="/register">{t('auth.register')}</Link>
        </p>
      )}
      <p className="small muted" style={{ textAlign: 'center', margin: 0 }}>
        {t('auth.forgotHint')}
      </p>
    </AuthShell>
  );
}

export function RegisterPage() {
  const { t } = useTranslation();
  const { register, status } = useAuth();
  const navigate = useNavigate();
  const config = useAuthConfig();
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (status === 'authenticated') return <Navigate to="/" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await register(email.trim(), password, name.trim());
      navigate('/', { replace: true });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell title={t('auth.registerTitle')}>
      {config.data?.registrationEnabled === false && <div className="alert warn">{t('errors.registration_disabled')}</div>}
      {config.data?.googleEnabled && (
        <>
          <GoogleButton />
          <div className="divider">{t('auth.or')}</div>
        </>
      )}
      <form className="stack" onSubmit={submit}>
        <label className="field">
          {t('auth.name')}
          <input type="text" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="field">
          {t('auth.email')}
          <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label className="field">
          {t('auth.password')}
          <input type="password" autoComplete="new-password" required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} />
          <span className="small">{t('auth.passwordRule')}</span>
        </label>
        <ErrorBox error={error} />
        <button className="btn primary block" disabled={busy}>
          {t('auth.createAccount')}
        </button>
      </form>
      <p className="small muted" style={{ textAlign: 'center', margin: 0 }}>
        {t('auth.haveAccount')} <Link to="/login">{t('auth.signIn')}</Link>
      </p>
    </AuthShell>
  );
}
