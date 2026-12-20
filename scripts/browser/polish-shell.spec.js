const { test, expect } = require('@playwright/test');

// Run against the integrated sandbox; this lane never starts a second server.
test('polish-shell: bounded accounts, paired navigation and native menu focus', async ({ page }) => {
  if (!process.env.PG_DEMO_USERNAME || !process.env.PG_DEMO_PASSWORD) {
    throw new Error('Set PG_DEMO_USERNAME and PG_DEMO_PASSWORD for the isolated demo sandbox.');
  }
  await page.goto('/accounts/login/');
  await page.getByRole('textbox', { name: 'Username', exact: true }).fill(process.env.PG_DEMO_USERNAME);
  await page.getByLabel('Password', { exact: true }).fill(process.env.PG_DEMO_PASSWORD);
  await page.getByRole('button', { name: 'Sign In', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Your Book Clubs', exact: true })).toBeVisible();
  const opener = page.getByRole('button', { name: 'Open navigation', exact: true });
  await opener.click();
  const navigation = page.getByRole('dialog', { name: 'Navigation', exact: true });
  await expect(navigation).toBeVisible();
  await expect(navigation.getByRole('button', { name: 'Close navigation' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(navigation).not.toBeVisible();
  await expect(opener).toBeFocused();

  await page.goto('/accounts/profile/');
  for (const width of [320, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 1000 });
    for (const name of ['Profile', 'Change Email', 'Change Password', 'Third-Party Accounts']) {
      const settings = page.getByRole('navigation', { name: 'Account settings', exact: true });
      await settings.getByRole('link', { name, exact: true }).click();
      await expect(settings.getByRole('link', { name, exact: true })).toHaveAttribute('aria-current', 'page');
      expect(await page.locator('.pg-account-content').evaluate(node => node.getBoundingClientRect().width)).toBeLessThanOrEqual(704);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      if (width <= 390) {
        const links = settings.locator('a');
        const first = await links.nth(0).boundingBox();
        const second = await links.nth(1).boundingBox();
        expect(first.y).toBe(second.y);
        expect(second.x).toBeGreaterThan(first.x);
      }
    }
  }

  await page.setViewportSize({ width: 768, height: 1000 });
  await page.locator('.pg-club-switcher > summary').click();
  const menu = page.locator('.pg-club-switcher > .pg-dropdown-content');
  await expect(menu).toBeVisible();
  const bounds = await menu.boundingBox();
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(768);
  await expect(menu.locator('.pg-menu-divider')).toContainText('Your Book Clubs');
});
