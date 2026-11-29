import type { ReactNode } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router';
import { useAuth } from './auth/AuthContext';
import { Layout, Spinner } from './components/Layout';
import { AdminLayout } from './pages/admin/AdminLayout';
import { ContentPage } from './pages/admin/ContentPage';
import { ImportPage } from './pages/admin/ImportPage';
import { AdminAttemptPage, ResultsPage } from './pages/admin/ResultsPage';
import { TestEditorPage } from './pages/admin/TestEditorPage';
import { UsersPage } from './pages/admin/UsersPage';
import { LoginPage, RegisterPage } from './pages/AuthPages';
import { AttemptPage, HistoryPage, ResultPage } from './pages/HistoryPages';
import { SettingsPage } from './pages/SettingsPage';
import { TestRunPage } from './pages/TestRunPage';
import { TestsPage } from './pages/TestsPage';
import { TestStartPage } from './pages/TestStartPage';
import { SyncManager } from './sync/SyncManager';

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === 'loading') return <Spinner />;
  if (status === 'anonymous') return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <>{children}</>;
}

function RequireAdmin({ children }: { children: ReactNode }) {
  const { isAdmin } = useAuth();
  return isAdmin ? <>{children}</> : <Navigate to="/" replace />;
}

export function App() {
  return (
    <>
      <SyncManager />
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route
          element={
            <RequireAuth>
              <Layout />
            </RequireAuth>
          }
        >
          <Route index element={<TestsPage />} />
          <Route path="tests/:testId" element={<TestStartPage />} />
          <Route path="tests/:testId/run" element={<TestRunPage />} />
          <Route path="result/:attemptId" element={<ResultPage />} />
          <Route path="history" element={<HistoryPage />} />
          <Route path="history/:attemptId" element={<AttemptPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route
            path="admin"
            element={
              <RequireAdmin>
                <AdminLayout />
              </RequireAdmin>
            }
          >
            <Route index element={<ContentPage />} />
            <Route path="tests/:id" element={<TestEditorPage />} />
            <Route path="import" element={<ImportPage />} />
            <Route path="users" element={<UsersPage />} />
            <Route path="results" element={<ResultsPage />} />
            <Route path="results/:id" element={<AdminAttemptPage />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </>
  );
}
