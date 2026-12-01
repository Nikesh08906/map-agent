import { expect, test } from '@playwright/test'

import { newEmail, PASSWORD, register, signIn, signUpAndIn } from './support'

test('signed-out visitors are sent to sign in, then back to the page they asked for', async ({
  page,
}) => {
  const email = newEmail()
  await register(page, email)
  await page.goto('/agents')
  await expect(page).toHaveURL(/\/login\?next=%2Fagents$/)
  await signIn(page, email)
  await expect(page).toHaveURL(/\/agents$/)
  await expect(page.getByRole('heading', { name: 'Agents' })).toBeVisible()
  // The catalogue comes from the real API.
  await expect(page.getByRole('heading', { name: 'Manager Agent' })).toBeVisible()
})

test('a reload keeps the session (refresh cookie), and signing out ends it', async ({ page }) => {
  await signUpAndIn(page, 'Reload Tester')
  await page.goto('/settings')
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
  await expect(page.getByText('Reload Tester').first()).toBeVisible()

  await page.getByRole('button', { name: 'Sign out' }).first().click()
  await expect(page).toHaveURL(/\/login/)
  await page.goto('/tasks')
  await expect(page).toHaveURL(/\/login\?next=%2Ftasks$/)
})

test('a wrong password is refused with the server message', async ({ page }) => {
  const email = newEmail()
  await register(page, email)
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(`${PASSWORD}-wrong`)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('alert')).toContainText('Could not sign in')
  await expect(page).toHaveURL(/\/login/)
})
