/**
 * The access token lives only in memory (never in localStorage), so script injection can't
 * read it from storage and closing the tab forgets it. The httpOnly refresh cookie restores
 * a session on reload.
 */
type Listener = () => void

let accessToken: string | null = null
const listeners = new Set<Listener>()

export const session = {
  token(): string | null {
    return accessToken
  },
  set(token: string | null): void {
    accessToken = token
    for (const listener of listeners) listener()
  },
  subscribe(listener: Listener): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },
}
