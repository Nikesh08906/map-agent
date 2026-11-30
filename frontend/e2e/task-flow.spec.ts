import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test } from '@playwright/test'

import { signUpAndIn } from './support'

const SALES = path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures', 'sales.csv')

test('upload, create a task, approve the plan, watch it run, read and download the result', async ({
  page,
}) => {
  test.setTimeout(120_000)
  await signUpAndIn(page)

  // Upload in the file library and wait for the server to scan and process it.
  await page.goto('/knowledge')
  await page.locator('input[type=file]').setInputFiles(SALES)
  const row = page.getByRole('listitem').filter({ hasText: 'sales.csv' })
  await expect(row.getByText('Ready')).toBeVisible({ timeout: 30_000 })

  // New task with that file, plan approval on, PDF and CSV exports.
  await page.getByRole('link', { name: 'New task' }).click()
  await page.getByLabel(/^Goal/).fill('Which regions sell the most, by revenue?')
  await page.getByLabel(/sales\.csv/).check()
  await page.getByLabel('CSV', { exact: true }).check()
  await page.getByRole('button', { name: 'Start task' }).click()
  await expect(page).toHaveURL(/\/tasks\/[0-9a-f-]{36}$/)

  // The Manager plans; the plan waits for approval, shown inline with live activity.
  const card = page.getByRole('article').filter({ hasText: 'Plan approval' })
  await expect(card).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText('Waiting for you to approve the plan')).toBeVisible()
  const plan = page.getByRole('region', { name: 'Plan' })
  await expect(plan.getByText('Compute revenue by region.')).toBeVisible()
  await card.getByRole('button', { name: 'Approve' }).click()

  // Steps run, verification passes, the report is delivered.
  await expect(page.getByText('Run finished')).toBeVisible({ timeout: 60_000 })
  await expect(page.getByRole('main').getByText('Completed').first()).toBeVisible()
  await page.getByRole('link', { name: 'Open the result' }).click()

  await expect(page.getByRole('heading', { name: 'Revenue by region', level: 1 })).toBeVisible()
  await expect(page.getByText('Revenue by region was computed.')).toBeVisible()
  await expect(page.getByRole('region', { name: 'Verification' })).toContainText('Pass')
  // The chart is the real SVG rendered by the backend, shown as an image.
  await expect(page.getByRole('img', { name: /Chart/ })).toBeVisible()

  // Exports are produced by the isolated renderer; wait for the PDF, then download it.
  const downloads = page.getByRole('region', { name: 'Downloads' })
  await expect(downloads.getByText(/\.pdf/)).toBeVisible({ timeout: 60_000 })
  const pdfRow = downloads.getByRole('listitem').filter({ hasText: '.pdf' })
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    pdfRow.getByRole('button', { name: 'Download' }).click(),
  ])
  expect(download.suggestedFilename()).toMatch(/\.pdf$/)
  const file = await download.path()
  const { readFile } = await import('node:fs/promises')
  const bytes = await readFile(file)
  expect(bytes.subarray(0, 5).toString()).toBe('%PDF-')

  // The result is listed in the history.
  await page.getByRole('link', { name: 'Results' }).click()
  await expect(page.getByRole('link', { name: /Revenue by region/ })).toBeVisible()
})

test('one user cannot open another user’s task', async ({ browser }) => {
  const owner = await browser.newPage()
  await signUpAndIn(owner, 'Owner')
  await owner.getByLabel(/^Goal/).fill('A private goal that nobody else may read.')
  await owner.getByLabel('Let me approve the plan before work starts').check()
  await owner.getByRole('button', { name: 'Start task' }).click()
  await expect(owner).toHaveURL(/\/tasks\/[0-9a-f-]{36}$/)
  const taskUrl = new URL(owner.url()).pathname

  const other = await browser.newPage()
  await signUpAndIn(other, 'Someone else')
  await other.goto(taskUrl)
  await expect(other.getByRole('alert')).toContainText('Task not available')
  await expect(other.getByText('A private goal')).toHaveCount(0)
})
