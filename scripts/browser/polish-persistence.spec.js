const { test, expect } = require('@playwright/test');

test('Pet Goblin keyboard and button saves survive a server reload', async ({ page, baseURL }) => {
  await page.goto('/accounts/login/');
  await page.getByRole('textbox', { name: 'Username', exact: true }).fill(process.env.PG_DEMO_USERNAME);
  await page.getByLabel('Password', { exact: true }).fill(process.env.PG_DEMO_PASSWORD);
  await page.getByRole('button', { name: 'Sign In', exact: true }).click();
  await page.waitForURL(baseURL + '/');
  await page.goto('/pet-goblin/');

  const rename = page.getByRole('button', { name: 'Rename goblin', exact: true });
  const input = page.getByRole('textbox', { name: 'Goblin name', exact: true });
  for (const [name, keyboard] of [['Bookworm', true], ['Shelf Goblin', false]]) {
    await rename.click();
    await expect(input).toBeFocused();
    await input.fill(name);
    const saved = page.waitForResponse(response => response.request().method() === 'PATCH' &&
      response.url().endsWith('/pet-goblin/'));
    if (keyboard) await input.press('Enter');
    else await page.getByRole('button', { name: 'Save goblin name', exact: true }).click();
    expect((await saved).ok()).toBe(true);
    await expect(rename).toBeFocused();
    await page.reload();
    await expect(rename).toHaveText(name);
  }
  await rename.click();
  await input.fill('Discard this');
  await input.press('Escape');
  await expect(rename).toBeFocused();
  await page.reload();
  await expect(rename).toHaveText('Shelf Goblin');
});
