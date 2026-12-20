const { test, expect } = require('@playwright/test');

test.describe('polish forms', () => {
  let cookies, club;
  test.beforeAll(async ({ browser, baseURL }) => {
    const context = await browser.newContext();
    try {
      const page = await context.newPage();
      await page.goto('/accounts/login/');
      await page.getByRole('textbox', { name: 'Username', exact: true }).fill(process.env.PG_DEMO_USERNAME);
      await page.getByLabel('Password', { exact: true }).fill(process.env.PG_DEMO_PASSWORD);
      await page.getByRole('button', { name: 'Sign In', exact: true }).click();
      await page.waitForURL(baseURL + '/');
      club = await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' })
        .locator('.pg-club-card-link').getAttribute('href');
      cookies = await context.cookies();
    } finally { await context.close(); }
  });
  test.beforeEach(async ({ context }) => { await context.addCookies(cookies); });

  test('settings save announces success beyond the toast timeout and supports Enter', async ({ page }) => {
    await page.goto(club + 'config/');
    const name = page.getByRole('textbox', { name: 'Book Club Name', exact: true });
    const original = await name.inputValue();
    const renamed = original + ' polished';
    await name.fill(renamed);
    await name.press('Enter');
    const status = page.locator('#settings-feedback');
    await expect(status).toHaveAttribute('role', 'status');
    await expect(status).toContainText(`Book club renamed to "${renamed}"!`);
    await expect(page.getByRole('button', { name: 'Save Book Club Settings', exact: true })).toBeEnabled();
    // Success must remain available to read after the shared toast's five-second lifetime.
    await page.waitForTimeout(5500);
    await expect(status).toContainText(renamed);
    await page.reload();
    await expect(name).toHaveValue(renamed);
    await expect(status).toBeEmpty();
    await name.fill(original);
    await page.getByRole('button', { name: 'Save Book Club Settings', exact: true }).click();
    await expect(status).toContainText(`Book club renamed to "${original}"!`);
  });

  for (const route of ['polls/create/', 'meetings/create/', 'meetings/proposals/create/']) {
    test(`${route} bounded actions fit phone and desktop in both themes`, async ({ page }) => {
      await page.goto(club + route);
      const form = page.locator('.pg-task-form');
      await expect(form).toBeVisible();
      for (const width of [320, 1440]) {
        await page.setViewportSize({ width, height: 1000 });
        for (const ink of [false, true]) {
          await page.evaluate(ink => window.updateTheme(ink), ink);
          const bounds = await form.boundingBox();
          expect(bounds.width).toBeLessThanOrEqual(704);
          expect(bounds.x).toBeGreaterThanOrEqual(0);
          expect(bounds.x + bounds.width).toBeLessThanOrEqual(width);
          const actions = form.locator('.pg-form-actions');
          await expect(actions.getByRole('link', { name: 'Cancel', exact: true })).toBeVisible();
          await expect(actions.getByRole('button')).toHaveCount(1);
          expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
        }
      }
    });
  }
});
