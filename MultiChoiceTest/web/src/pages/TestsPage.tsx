import { useLiveQuery } from 'dexie-react-hooks';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { useAuth } from '../auth/AuthContext';
import { Spinner } from '../components/Layout';
import { db } from '../db/db';
import { statsByTest, type TestStats } from '../quiz/engine';
import { useOnline } from '../sync/connectivity';

export function StatsLine({ stats }: { stats?: TestStats }) {
  const { t } = useTranslation();
  if (!stats || stats.attempts === 0) return <span className="small muted">{t('tests.notTaken')}</span>;
  return (
    <span className="small muted">
      {t('tests.last')} <b>{stats.last}%</b> · {t('tests.best')} <b>{stats.best}%</b> · {t('tests.attempts', { count: stats.attempts })}
    </span>
  );
}

export function TestsPage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const online = useOnline();
  const data = useLiveQuery(async () => {
    const [groups, tests, attempts, inProgress, fetchedAt] = await Promise.all([
      db.groups.toArray(),
      db.tests.toArray(),
      db.attempts.where('userId').equals(user!.id).toArray(),
      db.inProgress.where('userId').equals(user!.id).toArray(),
      db.kv.get('catalogFetchedAt'),
    ]);
    return { groups, tests, stats: statsByTest(attempts), paused: new Set(inProgress.map((p) => p.testId)), fetchedAt: fetchedAt?.value };
  }, [user?.id]);

  if (!data) return <Spinner />;

  const groups = [...data.groups].sort((a, b) => a.order - b.order || a.id - b.id);
  const testsOf = (groupId: number) => data.tests.filter((x) => x.groupId === groupId).sort((a, b) => a.order - b.order || a.id - b.id);

  if (data.tests.length === 0) {
    return (
      <div className="empty">
        {data.fetchedAt ? t('tests.empty') : online ? <Spinner /> : t('tests.neverSynced')}
      </div>
    );
  }

  return (
    <div>
      <h1>{t('tests.title')}</h1>
      {groups.map((g) => {
        const tests = testsOf(g.id);
        if (tests.length === 0) return null;
        return (
          <section key={g.id}>
            <h2>{g.title}</h2>
            {tests.map((test) => (
              <Link key={test.id} to={`/tests/${test.id}`} className="card card-link">
                <div className="row-between">
                  <h3 className="grow">{test.title}</h3>
                  {data.paused.has(test.id) && <span className="badge warn">{t('tests.paused')}</span>}
                </div>
                <div className="row-between">
                  <StatsLine stats={data.stats.get(test.id)} />
                  <span className="small muted">{t('tests.questions', { count: test.questions.length })}</span>
                </div>
              </Link>
            ))}
          </section>
        );
      })}
    </div>
  );
}
