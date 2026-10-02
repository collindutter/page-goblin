const { test, expect } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');

test.describe('club cycle resource flows', () => {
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
  test.beforeEach(async ({ context, page }) => {
    // Create the page before importing cookies into its context.
    await page.goto('about:blank');
    await context.addCookies(cookies);
  });

  test('home progress saves through the existing endpoint and survives reload', async ({ page }) => {
    await page.goto(club);
    const slider = page.getByRole('slider', { name: 'Reading progress', exact: true });
    await expect(slider).toBeVisible();
    const initial = await slider.inputValue();
    const value = initial === '100' ? '0' : '100';
    const response = page.waitForResponse(response => response.request().method() === 'PATCH' &&
      response.url().endsWith('/current-book-progress/'));
    await slider.focus();
    await slider.press(value === '100' ? 'End' : 'Home');
    expect((await response).ok()).toBe(true);
    await page.reload();
    await expect(slider).toHaveValue(value);
    await expect(page.getByRole('radio', { name: 'This read', exact: true })).toBeChecked();
  });

  test('tabs retain scroll, history and compact controls', async ({ page }, testInfo) => {
    await page.goto(club);
    await page.evaluate(() => document.fonts.ready);
    await page.evaluate(() => scrollTo(0, 0));
    for (const name of ['Choose next', 'Meet', 'Shelf', 'People', 'Organize', 'This read']) {
      await page.getByRole('radio', { name, exact: true }).check();
      await expect(page.locator('.pg-tab-content:visible')).toHaveCount(1);
      expect(await page.evaluate(() => scrollY)).toBe(0);
      if (process.env.PG_SCREENSHOTS) {
        fs.mkdirSync(process.env.PG_SCREENSHOTS, { recursive: true });
        await page.screenshot({ path: path.join(process.env.PG_SCREENSHOTS,
          `${testInfo.project.name}-${name.toLowerCase().replaceAll(' ', '-')}.png`), fullPage: true });
      }
    }
    await page.goBack();
    await expect(page.getByRole('radio', { name: 'Organize', exact: true })).toBeChecked();
    await page.goForward();
    await expect(page.getByRole('radio', { name: 'This read', exact: true })).toBeChecked();
    await page.reload();
    await expect(page.getByRole('radio', { name: 'This read', exact: true })).toBeChecked();
  });

  test('ranked ballots keep keyboard and drag ordering through save and edit', async ({ page }) => {
    await page.goto(club);
    await page.getByRole('link', { name: 'Vote Now', exact: true }).first().click();
    const list = page.locator('#sortable-options');
    await expect(list).toBeVisible();
    const titles = list.locator(':scope > [data-option-id]:not(.sortable-fallback) h3');
    const original = await titles.allTextContents();
    expect(original.length).toBeGreaterThan(1);
    const first = list.locator('.pg-drag-handle').first();
    await first.focus();
    await first.press('ArrowDown');
    await expect(titles).toHaveText([original[1], original[0], ...original.slice(2)]);
    // Restore a known order before the pointer gesture.
    await page.reload();
    const handle = list.locator('.pg-drag-handle').first();
    const target = list.locator('[data-option-id]').nth(1);
    await target.scrollIntoViewIfNeeded();
    const start = await handle.boundingBox();
    const end = await target.boundingBox();
    await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2);
    await page.mouse.down();
    await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2 + 8);
    await expect(page.locator('.sortable-fallback')).toBeVisible();
    await page.mouse.move(end.x + end.width / 2, end.y + end.height - 3, { steps: 12 });
    await expect(titles).toHaveText([original[1], original[0], ...original.slice(2)]);
    await page.mouse.up();
    await expect(titles).toHaveText([original[1], original[0], ...original.slice(2)]);
    await page.getByRole('button', { name: 'Submit Vote', exact: true }).click();
    await expect(page.getByRole('link', { name: 'Change Vote', exact: true })).toBeVisible();
    await page.getByRole('link', { name: 'Change Vote', exact: true }).click();
    await expect(titles).toHaveText([original[1], original[0], ...original.slice(2)]);
    await page.getByRole('link', { name: 'Cancel', exact: true }).click();
    await expect(page.getByRole('link', { name: 'Change Vote', exact: true })).toBeVisible();
  });
});
