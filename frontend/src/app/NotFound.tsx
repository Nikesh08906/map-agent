import { Link } from 'react-router'

export function NotFound() {
  return (
    <section className="max-w-2xl">
      <h1 className="text-2xl font-semibold tracking-tight">Page not found</h1>
      <p className="mt-2 text-muted">This address does not exist.</p>
      <Link to="/" className="mt-4 inline-block underline">
        Start a new task
      </Link>
    </section>
  )
}
