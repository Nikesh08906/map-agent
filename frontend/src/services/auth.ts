import { z } from 'zod'

import { apiFetch, apiRequest, setRefreshHandler } from './http'
import { session } from './session'

export const userSchema = z.object({
  id: z.string(),
  email: z.string(),
  display_name: z.string(),
  is_admin: z.boolean(),
  created_at: z.string(),
})
export type User = z.infer<typeof userSchema>

const tokenSchema = z.object({ access_token: z.string(), expires_in: z.number() })
const loginSchema = tokenSchema.extend({ user: userSchema })

// The refresh and logout endpoints rely on the httpOnly cookie; this header is the CSRF
// defence the API requires for them (browsers can't add it cross-site without CORS).
const XHR = { 'X-Requested-With': 'XMLHttpRequest' }

export async function login(email: string, password: string): Promise<User> {
  const body = await apiRequest('/auth/login', loginSchema, {
    method: 'POST',
    json: { email, password },
    retryAuth: false,
  })
  session.set(body.access_token)
  return body.user
}

export function register(email: string, password: string, displayName: string): Promise<User> {
  return apiRequest('/auth/register', userSchema, {
    method: 'POST',
    json: { email, password, display_name: displayName },
    retryAuth: false,
  })
}

/** Exchange the refresh cookie for a new access token. False when there is no session. */
export async function refresh(): Promise<boolean> {
  const response = await apiFetch('/auth/refresh', {
    method: 'POST',
    headers: XHR,
    retryAuth: false,
  }).catch(() => null)
  if (!response?.ok) {
    session.set(null)
    return false
  }
  const parsed = tokenSchema.safeParse(await response.json().catch(() => null))
  session.set(parsed.success ? parsed.data.access_token : null)
  return parsed.success
}

setRefreshHandler(refresh)

export async function logout(): Promise<void> {
  await apiFetch('/auth/logout', { method: 'POST', headers: XHR, retryAuth: false }).catch(
    () => null,
  )
  session.set(null)
}

export function fetchMe(): Promise<User> {
  return apiRequest('/users/me', userSchema)
}
