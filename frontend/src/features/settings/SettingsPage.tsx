import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type SubmitEvent } from 'react'

import { Button, ErrorNotice, Field, Loading, PageHeader, TextInput } from '@/components/ui'
import { useAuth } from '@/features/auth/context'
import { formatDate } from '@/lib/format'
import { formText } from '@/lib/forms'
import { changePassword, listSessions, revokeSession, updateProfile } from '@/services/api'
import { fetchMe } from '@/services/auth'

export function SettingsPage() {
  const { state, setUser, logout } = useAuth()
  const queryClient = useQueryClient()
  const [saved, setSaved] = useState<string | null>(null)
  const user = state.status === 'signed-in' ? state.user : null

  const profile = useMutation({
    mutationFn: async (name: string) => {
      await updateProfile(name)
      return fetchMe()
    },
    onSuccess: (me) => {
      setUser(me)
      setSaved('Profile saved.')
    },
  })
  const password = useMutation({
    mutationFn: ({ current, next }: { current: string; next: string }) =>
      changePassword(current, next),
    onSuccess: () => {
      setSaved('Password changed. Other sessions were signed out.')
      void queryClient.invalidateQueries({ queryKey: ['sessions'] })
    },
  })
  const sessions = useQuery({ queryKey: ['sessions'], queryFn: listSessions })
  const revoke = useMutation({
    mutationFn: revokeSession,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['sessions'] }),
  })

  function onProfile(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    setSaved(null)
    profile.mutate(formText(new FormData(event.currentTarget), 'display_name'))
  }
  function onPassword(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    setSaved(null)
    const form = event.currentTarget
    const data = new FormData(form)
    password.mutate(
      { current: formText(data, 'current_password'), next: formText(data, 'new_password') },
      {
        onSuccess: () => {
          form.reset()
        },
      },
    )
  }

  return (
    <section className="max-w-2xl space-y-8">
      <PageHeader title="Settings" />
      {saved ? (
        <p role="status" className="text-sm">
          {saved}
        </p>
      ) : null}

      <form className="space-y-3" onSubmit={onProfile} aria-label="Profile">
        <h2 className="text-lg font-semibold">Profile</h2>
        <p className="text-sm text-muted">{user?.email}</p>
        <Field label="Name">
          <TextInput
            name="display_name"
            defaultValue={user?.display_name}
            required
            maxLength={100}
          />
        </Field>
        {profile.isError ? <ErrorNotice error={profile.error} title="Not saved" /> : null}
        <Button type="submit" disabled={profile.isPending}>
          Save profile
        </Button>
      </form>

      <form className="space-y-3" onSubmit={onPassword} aria-label="Password">
        <h2 className="text-lg font-semibold">Password</h2>
        <Field label="Current password">
          <TextInput
            name="current_password"
            type="password"
            autoComplete="current-password"
            required
          />
        </Field>
        <Field label="New password" hint="At least 12 characters.">
          <TextInput
            name="new_password"
            type="password"
            autoComplete="new-password"
            required
            maxLength={128}
          />
        </Field>
        {password.isError ? <ErrorNotice error={password.error} title="Not changed" /> : null}
        <Button type="submit" disabled={password.isPending}>
          Change password
        </Button>
      </form>

      <section aria-label="Sessions" className="space-y-3">
        <h2 className="text-lg font-semibold">Signed-in sessions</h2>
        {sessions.isPending ? <Loading /> : null}
        {sessions.isError ? <ErrorNotice error={sessions.error} /> : null}
        {revoke.isError ? <ErrorNotice error={revoke.error} title="Not signed out" /> : null}
        <ul className="divide-y divide-line rounded border border-line">
          {sessions.data?.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
              <span className="min-w-0 text-sm">
                <span className="block truncate">{s.user_agent ?? 'Unknown device'}</span>
                <span className="text-xs text-muted">
                  {s.current ? 'This session · ' : ''}
                  Last used {formatDate(s.last_used_at ?? s.created_at)}
                  {s.ip ? ` · ${s.ip}` : ''}
                </span>
              </span>
              {s.current ? (
                <Button variant="secondary" onClick={() => void logout()}>
                  Sign out
                </Button>
              ) : (
                <Button
                  variant="ghost"
                  disabled={revoke.isPending}
                  onClick={() => {
                    revoke.mutate(s.id)
                  }}
                >
                  Sign out
                </Button>
              )}
            </li>
          ))}
        </ul>
      </section>
    </section>
  )
}
