import { useState, type ReactNode, type SubmitEvent } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router'

import { Button, ErrorNotice, Field, TextInput } from '@/components/ui'
import { formText, safeNext } from '@/lib/forms'
import { register } from '@/services/auth'

import { useAuth } from './context'

function AuthFrame({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center px-4 py-10">
      <p className="text-lg font-semibold tracking-tight">MAP</p>
      <p className="mb-8 text-xs text-muted">Multi-Agent Task Automation</p>
      <h1 className="mb-6 text-2xl font-semibold tracking-tight">{title}</h1>
      {children}
    </main>
  )
}

export function LoginPage() {
  const { state, login } = useAuth()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const next = safeNext(params.get('next'))

  if (state.status === 'signed-in') return <Navigate to={next} replace />

  async function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError(null)
    try {
      await login(formText(form, 'email'), formText(form, 'password'))
      void navigate(next, { replace: true })
    } catch (caught) {
      setError(caught)
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame title="Sign in">
      <form className="space-y-4" onSubmit={(e) => void onSubmit(e)}>
        {params.get('registered') ? (
          <p role="status" className="text-sm">
            Account created. Sign in to continue.
          </p>
        ) : null}
        {error ? <ErrorNotice error={error} title="Could not sign in" /> : null}
        <Field label="Email">
          <TextInput name="email" type="email" autoComplete="email" required />
        </Field>
        <Field label="Password">
          <TextInput name="password" type="password" autoComplete="current-password" required />
        </Field>
        <Button type="submit" className="w-full" disabled={busy}>
          {busy ? 'Signing in…' : 'Sign in'}
        </Button>
      </form>
      <p className="mt-6 text-sm text-muted">
        No account?{' '}
        <Link className="text-black underline" to="/register">
          Create one
        </Link>
      </p>
    </AuthFrame>
  )
}

export function RegisterPage() {
  const navigate = useNavigate()
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  async function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError(null)
    try {
      await register(
        formText(form, 'email'),
        formText(form, 'password'),
        formText(form, 'display_name'),
      )
      void navigate('/login?registered=1', { replace: true })
    } catch (caught) {
      setError(caught)
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame title="Create an account">
      <form className="space-y-4" onSubmit={(e) => void onSubmit(e)}>
        {error ? <ErrorNotice error={error} title="Could not create the account" /> : null}
        <Field label="Name">
          <TextInput name="display_name" autoComplete="name" required maxLength={100} />
        </Field>
        <Field label="Email">
          <TextInput name="email" type="email" autoComplete="email" required />
        </Field>
        <Field label="Password" hint="At least 12 characters.">
          <TextInput
            name="password"
            type="password"
            autoComplete="new-password"
            required
            maxLength={128}
          />
        </Field>
        <Button type="submit" className="w-full" disabled={busy}>
          {busy ? 'Creating…' : 'Create account'}
        </Button>
      </form>
      <p className="mt-6 text-sm text-muted">
        Already registered?{' '}
        <Link className="text-black underline" to="/login">
          Sign in
        </Link>
      </p>
    </AuthFrame>
  )
}
