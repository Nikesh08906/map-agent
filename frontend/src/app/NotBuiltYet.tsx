interface NotBuiltYetProps {
  title: string
  phase: number
  purpose: string
}

/** Honest placeholder: states what the screen is for and which phase delivers it. */
export function NotBuiltYet({ title, phase, purpose }: NotBuiltYetProps) {
  return (
    <section className="max-w-2xl">
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      <p className="mt-2 text-muted">{purpose}</p>
      <p className="mt-6 border-t border-line pt-4 text-sm text-muted">
        Not implemented yet. This screen is delivered in Phase {phase}.
      </p>
    </section>
  )
}
