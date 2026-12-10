import { expect, test } from '@playwright/test'

const email = process.env.OPS_E2E_EMAIL
const password = process.env.OPS_E2E_PASSWORD

test.describe('dashboard navigation with live API data', () => {
  test.skip(!email || !password, 'Set OPS_E2E_EMAIL and OPS_E2E_PASSWORD for an authorized live deployment.')

  test.beforeEach(async ({ page }) => {
    await page.goto('/')
    await page.getByLabel('Email address').fill(email!)
    await page.getByLabel('Password').fill(password!)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()
  })

  test('the clusters KPI navigates to the cluster list', async ({ page }) => {
    await page.locator('.kpi-card').first().locator('.kpi-main').click()
    await expect(page).toHaveURL(/\/clusters(?:\?|$)/)
    await expect(page.getByRole('heading', { name: 'Clusters', exact: true })).toBeVisible()
  })

  test('a live cluster tile navigates to its detail page', async ({ page }) => {
    const tiles = page.locator('.cluster-card-open')
    if (await tiles.count() === 0) test.skip(true, 'The authenticated account has no visible clusters.')
    await tiles.first().click()
    await expect(page).toHaveURL(/\/clusters\//)
    await expect(page.getByRole('heading').first()).toBeVisible()
  })

  test('the mobile navigation remains interactive and closes after choosing a route', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByRole('button', { name: 'Open navigation menu' }).click()

    await page.getByRole('navigation', { name: 'Hoofdnavigatie' }).getByRole('button', { name: /Clusters/ }).click()

    await expect(page).toHaveURL(/\/clusters(?:\?|$)/)
    await expect(page.getByRole('button', { name: 'Open navigation menu' })).toHaveAttribute('aria-expanded', 'false')
  })

  test('the errors chart opens the events empty state', async ({ page }) => {
    await page.getByRole('button', { name: /Errors & warnings per day/ }).click()
    await expect(page).toHaveURL(/\/events(?:\?|$)/)
    await expect(page.getByRole('heading', { name: 'Errors & warnings', exact: true })).toBeVisible()
    await expect(page.getByText(/API does not provide event history/)).toBeVisible()
  })

  test('the theme switch changes mode, persists after reload, and remains visible on mobile', async ({ page }) => {
    const themeSwitch = page.getByRole('switch', { name: 'Dark mode' })
    await expect(themeSwitch).toHaveAttribute('aria-checked', 'true')

    await themeSwitch.click()
    await expect(themeSwitch).toHaveAttribute('aria-checked', 'false')
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')

    await page.reload()
    const persistedSwitch = page.getByRole('switch', { name: 'Dark mode' })
    await expect(persistedSwitch).toHaveAttribute('aria-checked', 'false')
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')

    await page.setViewportSize({ width: 390, height: 844 })
    await expect(persistedSwitch).toBeVisible()
  })
})
