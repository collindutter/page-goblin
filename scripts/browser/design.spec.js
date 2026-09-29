const { test, expect } = require('@playwright/test');

async function expectNoOverflow(page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

async function openNavigation(page) {
  const opener = page.getByRole('button', { name: 'Open navigation', exact: true });
  if (await opener.isVisible()) await opener.click();
}

test('public entrance is responsive and has a working sign-in link', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expectNoOverflow(page);
  await page.getByRole('link', { name: 'Sign in', exact: true }).first().click();
  await expect(page.getByRole('textbox', { name: 'Username', exact: true })).toBeVisible();
  await expect(page.getByLabel('Password', { exact: true })).toBeVisible();
  await expectNoOverflow(page);
});

test.describe('reading room', () => {
  let cookies;

  test.beforeAll(async ({ browser, baseURL }) => {
    if (!process.env.PG_DEMO_USERNAME || !process.env.PG_DEMO_PASSWORD) {
      throw new Error('Set PG_DEMO_USERNAME and PG_DEMO_PASSWORD to the demo credentials from src/demo/auth.py.');
    }
    const page = await browser.newPage();
    await page.goto(`${baseURL}/accounts/login/`);
    await page.getByRole('textbox', { name: 'Username', exact: true }).fill(process.env.PG_DEMO_USERNAME);
    await page.getByLabel('Password', { exact: true }).fill(process.env.PG_DEMO_PASSWORD);
    await page.getByRole('button', { name: 'Sign In', exact: true }).click();
    await page.waitForURL(baseURL + '/');
    cookies = await page.context().cookies();
    await page.close();
  });

  test.beforeEach(async ({ context, page }) => {
    await context.addCookies(cookies);
    await page.goto('/');
  });

  test('dashboard and club tabs retain their content', async ({ page }) => {
    await expectNoOverflow(page);
    await page.locator('.pg-club-card-link').first().click();
    for (const name of ['Books', 'Meetings', 'Members', 'Overview']) {
      const tab = page.getByRole('radio', { name, exact: true });
      await tab.check();
      await expect(tab).toBeChecked();
      await expect(page.locator('.pg-tab-content:visible')).toHaveCount(1);
      await expectNoOverflow(page);
    }
    await page.goBack();
    await expect(page.getByRole('radio', { name: 'Members', exact: true })).toBeChecked();
  });

  test('theme survives navigation and migrates saved preferences', async ({ page }) => {
    await openNavigation(page);
    await page.getByRole('button', { name: 'Use ink theme', exact: true }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'ink');
    await page.reload();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'ink');
    await page.evaluate(() => localStorage.setItem('theme', 'dim'));
    await page.reload();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'ink');
    await page.evaluate(() => localStorage.setItem('theme', 'emerald'));
    await page.reload();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'paper');
  });

  test('theme works when persistent storage is blocked', async ({ page }) => {
    await page.addInitScript(() => {
      Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('Blocked', 'SecurityError'); } });
    });
    await page.reload();
    await openNavigation(page);
    await page.getByRole('button', { name: 'Use ink theme', exact: true }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'ink');
  });

  test('mobile navigation traps focus and Escape restores its opener', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', 'Mobile navigation only.');
    const opener = page.getByRole('button', { name: 'Open navigation', exact: true });
    await opener.click();
    const dialog = page.getByRole('dialog', { name: 'Navigation', exact: true });
    await expect(dialog).toBeVisible();
    await expect(page.getByRole('button', { name: 'Close navigation', exact: true })).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    expect(await dialog.evaluate(node => node.contains(document.activeElement))).toBe(true);
    await page.keyboard.press('Escape');
    await expect(dialog).not.toBeVisible();
    await expect(opener).toBeFocused();
    await opener.click();
    await dialog.getByRole('link', { name: 'My Ratings', exact: true }).click();
    await expect(page).toHaveURL(/\/my-ratings\/$/);
    await expect(dialog).not.toBeVisible();
    await expectNoOverflow(page);
  });
});
