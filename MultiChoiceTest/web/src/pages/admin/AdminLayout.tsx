import { useTranslation } from 'react-i18next';
import { NavLink, Outlet } from 'react-router';
import { useOnline } from '../../sync/connectivity';

export function AdminLayout() {
  const { t } = useTranslation();
  const online = useOnline();
  return (
    <div>
      <nav className="subnav">
        <NavLink to="/admin" end>
          {t('admin.content')}
        </NavLink>
        <NavLink to="/admin/import">{t('admin.import')}</NavLink>
        <NavLink to="/admin/users">{t('admin.users')}</NavLink>
        <NavLink to="/admin/results">{t('admin.results')}</NavLink>
      </nav>
      {online ? <Outlet /> : <div className="alert warn">{t('admin.onlineOnly')}</div>}
    </div>
  );
}
