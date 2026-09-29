const { test, expect } = require('@playwright/test');
const AxeBuilder = require('@axe-core/playwright').default;

async function expectAccessible(page) {
  await page.waitForFunction(() => document.getAnimations().every(animation =>
    animation.playState !== 'running' || animation.effect.getComputedTiming().iterations === Infinity));
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(result.violations.map(issue => ({ id: issue.id, targets: issue.nodes.map(node => node.target) }))).toEqual([]);
}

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

test('landing contrast holds in both themes', async ({ page }) => {
  await page.goto('/');
  for (const ink of [false, true]) {
    await page.evaluate(ink => window.updateTheme(ink), ink);
    await expectAccessible(page);
  }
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
      if (name === 'Books') await expect(page.getByRole('heading', { name: 'Current book', exact: true })).toBeVisible();
      await expectNoOverflow(page);
    }
    await page.goBack();
    await expect(page.getByRole('radio', { name: 'Members', exact: true })).toBeChecked();
  });

  test('skip navigation preserves the selected club and settings tab', async ({ page }) => {
    await page.locator('.pg-club-card').filter({ hasText: 'Admin' }).first().locator('.pg-club-card-link').click();
    const club = page.url();
    for (const [url, name] of [[club + '#books', 'Books'], [club + 'config/#preferences', 'Preferences']]) {
      await page.goto(url);
      const tab = page.getByRole('radio', { name, exact: true });
      await expect(tab).toBeChecked();
      const skip = page.getByRole('link', { name: 'Skip to content' });
      await skip.focus();
      await skip.press('Enter');
      await expect(page.locator('main')).toBeFocused();
      await expect(tab).toBeChecked();
      await expect(page.locator('.pg-tab-content:visible')).toHaveCount(1);
    }
  });

  test('member avatars are square and form errors stay visible', async ({ page }) => {
    await page.locator('.pg-club-card-link').first().click();
    await page.getByRole('radio', { name: 'Members', exact: true }).check();
    const avatars = page.locator('.pg-tab-content:visible .pg-avatar > div');
    expect(await avatars.count()).toBeGreaterThan(0);
    for (const avatar of await avatars.all()) {
      const box = await avatar.boundingBox();
      expect(Math.abs(box.width - box.height)).toBeLessThan(1);
    }
    await page.goto('/book-clubs/create/');
    await page.locator('form').filter({ has: page.getByRole('button', { name: 'Create Book Club', exact: true }) })
      .evaluate(form => { form.noValidate = true; });
    await page.getByRole('button', { name: 'Create Book Club', exact: true }).click();
    await expect(page.locator('.pg-validator-hint').filter({ hasText: 'Book club name is required.' })).toBeVisible();
    await expectNoOverflow(page);
  });

  test('calendar menu stays closed until focused and closes on blur', async ({ page }) => {
    await page.locator('.pg-club-card').filter({ hasText: 'Admin' }).first().locator('.pg-club-card-link').click();
    await page.goto(page.url() + 'meetings/create/');
    await page.locator('select[name="book"]').selectOption({ index: 1 });
    const date = new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 16);
    await page.locator('input[name="meeting_at"]').fill(date);
    await page.locator('input[name="meeting_location"]').fill('The reading room');
    await page.getByRole('button', { name: 'Schedule Meeting', exact: true }).click();
    await page.getByRole('radio', { name: 'Meetings', exact: true }).check();
    const calendar = page.getByRole('link', { name: 'Google Calendar', exact: true, includeHidden: true });
    await expect(calendar).toHaveCount(1);
    await expect(calendar).not.toBeVisible();
    await page.locator('summary').filter({ hasText: 'Add to Calendar' }).click();
    await expect(calendar).toBeVisible();
    await page.locator('main').focus();
    await expect(calendar).not.toBeVisible();
  });

  test('reading-room contrast and control labels hold in both themes', async ({ page }) => {
    test.setTimeout(60000);
    const club = await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' })
      .locator('.pg-club-card-link').getAttribute('href');
    for (const ink of [false, true]) {
      await page.evaluate(ink => window.updateTheme(ink), ink);
      for (const path of ['/', club + '#books', club + '#members', club + 'config/#preferences', '/accounts/profile/']) {
        await page.goto(path);
        await expectAccessible(page);
      }
    }
  });

  test('ranking actions align with their book', async ({ page }) => {
    const club = await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' })
      .locator('.pg-club-card-link').getAttribute('href');
    for (const path of ['/global-ranking/', club + 'compare/']) {
      await page.goto(path);
      const button = page.getByRole('button', { name: /^(Start Ranking|Rank This|Mark as Read)$/ }).first();
      const row = page.locator('li.pg-list-row').filter({ has: button });
      const text = await row.locator('div').first().boundingBox();
      const action = await button.boundingBox();
      expect(Math.abs((text.y + text.height / 2) - (action.y + action.height / 2))).toBeLessThan(2);
    }
  });

  test('long usernames wrap without page overflow', async ({ page }, testInfo) => {
    const username = 'W'.repeat(40) + testInfo.project.name + Date.now().toString(36);
    await page.goto('/accounts/profile/');
    await page.getByRole('textbox', { name: 'Username', exact: true }).fill(username);
    await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/accounts/profile/') && response.request().method() === 'POST'),
      page.getByRole('button', { name: 'Save Changes', exact: true }).click(),
    ]);
    await page.goto('/');
    await expect(page.getByRole('heading', { level: 1 })).toContainText(username);
    await expectNoOverflow(page);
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
