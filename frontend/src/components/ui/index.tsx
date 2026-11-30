import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from 'react'

import { errorMessage, humanize } from '@/lib/format'
import { ApiError } from '@/services/http'

type Variant = 'primary' | 'secondary' | 'ghost'

const VARIANTS: Record<Variant, string> = {
  primary: 'bg-black text-white hover:bg-ink disabled:bg-subtle',
  secondary: 'border border-black bg-white text-black hover:bg-hover disabled:text-subtle',
  ghost: 'text-black underline-offset-4 hover:underline disabled:text-subtle',
}

export function Button({
  variant = 'primary',
  className = '',
  type = 'button',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center rounded px-3 py-1.5 text-sm font-medium disabled:cursor-not-allowed ${VARIANTS[variant]} ${className}`}
      {...props}
    />
  )
}

export function Field({
  label,
  hint,
  children,
}: {
  label: string
  hint?: string
  children: ReactNode
}) {
  return (
    <label className="block">
      <span className="text-sm font-medium">{label}</span>
      {children}
      {hint ? <span className="mt-1 block text-xs text-muted">{hint}</span> : null}
    </label>
  )
}

const INPUT = 'mt-1 block w-full rounded border border-line px-3 py-2 text-sm focus:border-black'

export function TextInput(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={INPUT} {...props} />
}

export function TextArea(props: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={`${INPUT} min-h-24`} {...props} />
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string
  description?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight break-words">{title}</h1>
        {description ? <p className="mt-1 text-muted">{description}</p> : null}
      </div>
      {actions ? <div className="flex gap-2">{actions}</div> : null}
    </header>
  )
}

/** Monochrome status: filled square = done, hollow = in progress or waiting, cross = failed. */
const DONE = new Set(['COMPLETED', 'SUCCEEDED', 'DONE', 'APPROVED', 'READY', 'CLEAN', 'PASS'])
const BAD = new Set(['FAILED', 'REJECTED', 'CANCELLED', 'EXPIRED', 'INFECTED', 'ERROR', 'FAIL'])

export function StatusBadge({ status }: { status: string }) {
  const mark = DONE.has(status) ? '■' : BAD.has(status) ? '✕' : '□'
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-xs whitespace-nowrap ${
        BAD.has(status) ? 'border-black font-semibold' : 'border-line'
      }`}
    >
      <span aria-hidden="true">{mark}</span>
      {humanize(status)}
    </span>
  )
}

export function ErrorNotice({ error, title }: { error: unknown; title?: string }) {
  const requestId = error instanceof ApiError ? error.requestId : null
  return (
    <div role="alert" className="rounded border border-black px-4 py-3 text-sm">
      <p className="font-medium">{title ?? 'Something went wrong'}</p>
      <p className="mt-1">{errorMessage(error)}</p>
      {requestId ? <p className="mt-1 text-xs text-muted">Request id {requestId}</p> : null}
    </div>
  )
}

export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <p role="status" className="text-sm text-muted">
      {label}…
    </p>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <p className="rounded border border-dashed border-line px-4 py-8 text-center text-sm text-muted">
      {children}
    </p>
  )
}
