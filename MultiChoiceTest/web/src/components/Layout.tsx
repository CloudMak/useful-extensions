import { useLiveQuery } from 'dexie-react-hooks';
import { useTranslation } from 'react-i18next';
import { NavLink, Outlet } from 'react-router';
import { useAuth } from '../auth/AuthContext';
import { db } from '../db/db';
import { useOnline } from '../sync/connectivity';

export function StatusBadges() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const online = useOnline();
  const pending = useLiveQuery(() => (user ? db.pending.where('userId').equals(user.id).count() : 0), [user?.id], 0);

  return (
    <div className="row" style={{ gap: 6 }}>
      {!online && <span className="badge warn">{t('status.offline')}</span>}
      {pending > 0 && (
        <span className="badge primary" title={t('status.unsentHint')}>
          {t('status.unsent', { count: pending })}
        </span>
      )}
    </div>
  );
}

export function Layout() {
  const { t } = useTranslation();
  const { isAdmin } = useAuth();

  return (
    <>
      <header className="app-header">
        <div className="app-header-inner">
          <NavLink to="/" className="brand">
            <img src="/favicon.svg" alt="" />
            QuizTrainer
          </NavLink>
          <StatusBadges />
          <nav className="nav">
            <NavLink to="/" end>
              {t('nav.tests')}
            </NavLink>
            <NavLink to="/history">{t('nav.history')}</NavLink>
            {isAdmin && <NavLink to="/admin">{t('nav.admin')}</NavLink>}
            <NavLink to="/settings">{t('nav.settings')}</NavLink>
          </nav>
        </div>
      </header>
      <main>
        <Outlet />
      </main>
    </>
  );
}

export function Spinner() {
  return <div className="spinner" role="status" aria-label="Loading" />;
}
