import { expect, type Page } from '@playwright/test'

export const PASSWORD = 'correct horse battery staple'

/** A fresh account per test, so tests never depend on each other's data. */
export function newEmail(): string {
  return `e2e-${crypto.randomUUID().slice(0, 8)}@example.com`
}

export async function register(page: Page, email: string, name = 'E2E User'): Promise<void> {
  await page.goto('/register')
  await page.getByLabel('Name').fill(name)
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByText('Account created. Sign in to continue.')).toBeVisible()
}

export async function signIn(page: Page, email: string): Promise<void> {
  if (!page.url().includes('/login')) await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
}

export async function signUpAndIn(page: Page, name?: string): Promise<string> {
  const email = newEmail()
  await register(page, email, name)
  await signIn(page, email)
  return email
}
