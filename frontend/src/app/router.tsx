import { createBrowserRouter, Outlet, type RouteObject } from 'react-router'

import { AgentsPage } from '@/features/agents/AgentsPage'
import { ApprovalsPage } from '@/features/approvals/ApprovalsPage'
import { LoginPage, RegisterPage } from '@/features/auth/AuthPages'
import { AuthProvider } from '@/features/auth/AuthProvider'
import { RequireAuth } from '@/features/auth/RequireAuth'
import { KnowledgePage } from '@/features/knowledge/KnowledgePage'
import { ResultPage } from '@/features/results/ResultPage'
import { ResultsPage } from '@/features/results/ResultsPage'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { NewTaskPage } from '@/features/tasks/NewTaskPage'
import { TaskDetailPage } from '@/features/tasks/TaskDetailPage'
import { TasksPage } from '@/features/tasks/TasksPage'
import { AppLayout } from '@/layouts/AppLayout'

import { NotFound } from './NotFound'

export const routes: RouteObject[] = [
  {
    element: (
      <AuthProvider>
        <Outlet />
      </AuthProvider>
    ),
    children: [
      { path: 'login', element: <LoginPage /> },
      { path: 'register', element: <RegisterPage /> },
      {
        path: '/',
        element: (
          <RequireAuth>
            <AppLayout />
          </RequireAuth>
        ),
        children: [
          { index: true, element: <NewTaskPage /> },
          { path: 'tasks', element: <TasksPage /> },
          { path: 'tasks/:taskId', element: <TaskDetailPage /> },
          { path: 'approvals', element: <ApprovalsPage /> },
          { path: 'results', element: <ResultsPage /> },
          { path: 'results/:resultId', element: <ResultPage /> },
          { path: 'agents', element: <AgentsPage /> },
          { path: 'knowledge', element: <KnowledgePage /> },
          { path: 'settings', element: <SettingsPage /> },
          { path: '*', element: <NotFound /> },
        ],
      },
    ],
  },
]

export const router = createBrowserRouter(routes)
