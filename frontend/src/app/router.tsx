import { createBrowserRouter } from 'react-router'

import { AppLayout } from '@/layouts/AppLayout'

import { NotBuiltYet } from './NotBuiltYet'

export const routes = [
  {
    path: '/',
    element: <AppLayout />,
    children: [
      {
        index: true,
        element: (
          <NotBuiltYet
            title="New task"
            phase={10}
            purpose="Describe a goal, attach files, review the plan and start the task."
          />
        ),
      },
      {
        path: 'tasks',
        element: (
          <NotBuiltYet title="Tasks" phase={10} purpose="Search and reopen previous tasks." />
        ),
      },
      {
        path: 'approvals',
        element: (
          <NotBuiltYet
            title="Approvals"
            phase={10}
            purpose="Approve or reject sensitive actions agents want to take."
          />
        ),
      },
      {
        path: 'results',
        element: (
          <NotBuiltYet title="Results" phase={10} purpose="Read and download verified results." />
        ),
      },
      {
        path: 'agents',
        element: (
          <NotBuiltYet
            title="Agents"
            phase={10}
            purpose="What each of the nine agents does and which tools it may use."
          />
        ),
      },
      {
        path: 'knowledge',
        element: (
          <NotBuiltYet
            title="Knowledge"
            phase={10}
            purpose="Your uploaded files, reusable across tasks."
          />
        ),
      },
      {
        path: 'settings',
        element: (
          <NotBuiltYet title="Settings" phase={10} purpose="Profile, password and sessions." />
        ),
      },
      {
        path: '*',
        element: (
          <NotBuiltYet title="Page not found" phase={10} purpose="This address does not exist." />
        ),
      },
    ],
  },
]

export const router = createBrowserRouter(routes)
