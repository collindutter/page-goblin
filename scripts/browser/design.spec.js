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
  await expect(page).toHaveURL(/\/accounts\/login\/$/);
  await expect(page.getByRole('textbox', { name: 'Username', exact: true })).toBeVisible();
  await expect(page.getByLabel('Password', { exact: true })).toBeVisible();
  await expectNoOverflow(page);
});

test('account forms separate the last field from the submit action', async ({ page }) => {
  for (const path of ['/accounts/login/', '/accounts/signup/', '/accounts/password/reset/']) {
    await page.goto(path);
    const form = page.locator('main form').first();
    const fields = await form.locator('fieldset').boundingBox();
    const submit = await form.getByRole('button', { name: /sign in|sign up|reset my password/i }).boundingBox();
    expect(submit.y - fields.y - fields.height).toBeGreaterThanOrEqual(15.99);
  }
});

test('sign-in contrast holds in both themes', async ({ page }) => {
  await page.goto('/');
  for (const ink of [false, true]) {
    await page.evaluate(ink => window.updateTheme(ink), ink);
    await expectAccessible(page);
  }
});

test.describe('application', () => {
  let cookies;

  test.beforeAll(async ({ browser, baseURL }) => {
    if (!process.env.PG_DEMO_USERNAME || !process.env.PG_DEMO_PASSWORD) {
      throw new Error('Set PG_DEMO_USERNAME and PG_DEMO_PASSWORD to the demo credentials from src/demo/auth.py.');
    }
    const page = await browser.newPage();
    await page.goto(`${baseURL}/accounts/login/`);
    await page.evaluate(() => document.fonts.ready);
    await page.getByRole('textbox', { name: 'Username', exact: true }).fill(process.env.PG_DEMO_USERNAME);
    await page.getByLabel('Password', { exact: true }).fill(process.env.PG_DEMO_PASSWORD);
    await page.getByRole('button', { name: 'Sign In', exact: true }).click();
    await page.waitForURL(baseURL + '/');
    await expect(page.getByRole('heading', { name: 'Your Book Clubs', exact: true })).toBeVisible();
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
    for (const name of ['Choose next', 'Meet', 'Shelf', 'People', 'This read']) {
      const tab = page.getByRole('radio', { name, exact: true });
      await tab.check();
      await expect(tab).toBeChecked();
      await expect(page.locator('.pg-tab-content:visible')).toHaveCount(1);
      if (name === 'This read') await expect(page.getByRole('heading', { name: 'Current Book', exact: true })).toBeVisible();
      await expectNoOverflow(page);
    }
    await page.goBack();
    await expect(page.getByRole('radio', { name: 'People', exact: true })).toBeChecked();
  });

  test('skip navigation preserves the selected club and settings tab', async ({ page }) => {
    await page.locator('.pg-club-card').filter({ hasText: 'Admin' }).first().locator('.pg-club-card-link').click();
    const club = page.url();
    for (const [url, name] of [[club + '#books', 'Shelf'], [club + 'config/#preferences', 'Preferences']]) {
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
    await page.getByRole('radio', { name: 'People', exact: true }).check();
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
    await page.getByRole('radio', { name: 'Meet', exact: true }).check();
    const calendar = page.locator('.pg-tab-content:visible').getByRole('link', { name: 'Google Calendar', exact: true, includeHidden: true });
    await expect(calendar).toHaveCount(1);
    await expect(calendar).not.toBeVisible();
    await page.locator('.pg-tab-content:visible summary').filter({ hasText: 'Add to Calendar' }).click();
    await expect(calendar).toBeVisible();
    await page.locator('main').focus();
    await expect(calendar).not.toBeVisible();
  });

  test('application contrast and control labels hold in both themes', async ({ page }) => {
    test.setTimeout(60000);
    const club = await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' })
      .locator('.pg-club-card-link').getAttribute('href');
    for (const ink of [false, true]) {
      await page.evaluate(ink => window.updateTheme(ink), ink);
      for (const path of ['/', club + '#overview', club + '#choose', club + '#books', club + '#members', club + '#admin', club + 'config/#preferences', '/accounts/profile/']) {
        await page.goto(path);
        await expectAccessible(page);
      }
    }
  });

  test('club home keeps the current read compact and controls visible', async ({ page }, testInfo) => {
    await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' }).locator('.pg-club-card-link').click();
    await page.evaluate(() => document.fonts.ready);
    const card = page.getByRole('region', { name: 'Current book', exact: true });
    await expect(card).toBeVisible();
    await expect(card.getByRole('slider', { name: 'Reading progress' })).toBeVisible();
    const box = await card.boundingBox();
    expect(box.height).toBeLessThan(testInfo.project.name === 'mobile' ? 420 : 300);
    const grid = await page.locator('.pg-club-home-grid').boundingBox();
    expect(grid.y).toBeGreaterThan(box.y + box.height);
    expect(grid.y - box.y - box.height).toBeLessThan(30);
    await page.getByRole('radio', { name: 'Shelf', exact: true }).check();
    await expect(page.locator('.pg-book-shelf')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Reading History', exact: true })).toBeVisible();
    await expectNoOverflow(page);
  });

  test('book search action aligns with its input rather than the label', async ({ page }) => {
    await page.locator('.pg-club-card').filter({ hasText: 'Admin' }).first().locator('.pg-club-card-link').click();
    await page.getByRole('radio', { name: 'Shelf', exact: true }).check();
    await page.getByRole('link', { name: 'Add Book', exact: true }).click();
    await page.evaluate(() => document.fonts.ready);
    const search = page.getByRole('textbox', { name: 'Search for a book' });
    const input = await search.boundingBox();
    const button = await search.locator('..').locator('..').locator('button').boundingBox();
    expect(input.height).toBeGreaterThanOrEqual(43);
    expect(input.height).toBeLessThanOrEqual(45);
    expect(Math.abs(button.height - input.height)).toBeLessThan(2);
    expect(Math.abs((button.y + button.height) - (input.y + input.height))).toBeLessThan(2);
  });

  test('profile labels wrap above controls and help aligns with their edge', async ({ page }) => {
    await page.goto('/accounts/profile/');
    await page.evaluate(() => document.fonts.ready);
    const field = page.locator('.pg-profile-form .pg-form-field').filter({ has: page.getByRole('textbox', { name: 'Goodreads profile' }) });
    await field.evaluate(node => { node.style.width = '105px'; });
    const label = await field.locator('.pg-floating-label > span').boundingBox();
    const input = await field.locator('input').boundingBox();
    const help = await field.locator('.pg-field-help').boundingBox();
    expect(label.height).toBeGreaterThan(30);
    expect(input.y - (label.y + label.height)).toBeGreaterThanOrEqual(4);
    expect(input.y - (label.y + label.height)).toBeLessThanOrEqual(10);
    expect(Math.abs(label.x - input.x)).toBeLessThan(2);
    expect(Math.abs(help.x - input.x)).toBeLessThan(2);
    expect(help.y).toBeGreaterThanOrEqual(input.y + input.height + 6);
  });

  test('member entry has a field-to-action gap and status aligns under the name', async ({ page }) => {
    await page.locator('.pg-club-card').filter({ hasText: 'Admin' }).first().locator('.pg-club-card-link').click();
    await page.getByRole('radio', { name: 'People', exact: true }).check();
    await page.evaluate(() => document.fonts.ready);
    const panel = page.locator('.pg-tab-content:visible .pg-section-stack');
    const section = panel.locator('section').filter({ has: page.getByRole('heading', { name: 'Add Member' }) });
    const fieldset = await section.locator('form fieldset').boundingBox();
    const button = await section.getByRole('button', { name: 'Add Member' }).boundingBox();
    expect(button.y - (fieldset.y + fieldset.height)).toBeGreaterThanOrEqual(14);
    expect(button.y - (fieldset.y + fieldset.height)).toBeLessThanOrEqual(18);
    const row = panel.locator('.pg-list-row:has(.pg-list-col-grow > div:nth-child(2) .pg-badge)').first();
    const name = await row.locator('.pg-list-col-grow > div:first-child a').last().boundingBox();
    const status = await row.locator('.pg-list-col-grow > div:nth-child(2) .pg-badge').first().boundingBox();
    expect(Math.abs(status.x - name.x)).toBeLessThan(3);
    expect(status.y).toBeGreaterThan(name.y + name.height);
  });

  test('club navigation stays above its content without duplicate header rules', async ({ page }) => {
    await page.locator('.pg-club-card-link').first().click();
    await expect(page.locator('.pg-club-heading')).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const header = await page.locator('.pg-club-heading').boundingBox();
    const tab = await page.getByRole('radio', { name: 'This read', exact: true }).boundingBox();
    expect(tab.y).toBeGreaterThan(header.y + header.height);
    expect(tab.y - header.y - header.height).toBeLessThan(20);
    await page.getByRole('radio', { name: 'Choose next', exact: true }).check();
    await expect(page).toHaveURL(/#choose$/);
    expect(await page.evaluate(() => scrollY)).toBe(0);
  });

  test('navigation text starts at the same inset beside icons and club marks', async ({ page }, testInfo) => {
    await openNavigation(page);
    const navigation = page.getByRole('dialog', { name: 'Navigation' });
    await page.evaluate(() => document.fonts.ready);
    const starts = await navigation.locator('.pg-nav-link').filter({ hasText: /Dashboard|My Ratings|The Seasoned Readers/ })
      .evaluateAll(links => links.map(link => {
        const label = link.querySelector('.pg-nav-name');
        if (label) return label.getBoundingClientRect().x;
        const text = [...link.childNodes].find(node => node.nodeType === Node.TEXT_NODE && node.textContent.trim());
        const range = document.createRange();
        range.selectNodeContents(text);
        return range.getBoundingClientRect().x;
      }));
    expect(starts).toHaveLength(3);
    expect(Math.max(...starts) - Math.min(...starts)).toBeLessThan(2);
  });

  test('ratings table retains native columns and labels stacked mobile rows', async ({ page }, testInfo) => {
    await page.goto('/my-ratings/');
    const table = page.locator('table.pg-table');
    const ratingHeading = table.getByRole('columnheader', { name: 'Rating', exact: true });
    await expect(ratingHeading).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const geometry = await ratingHeading.evaluate(heading => {
      const table = heading.closest('table');
      const wrapper = table.parentElement;
      const range = document.createRange();
      range.selectNodeContents(heading);
      return {
        display: getComputedStyle(table).display,
        width: table.getBoundingClientRect().width,
        headingLines: range.getClientRects().length,
        localOverflow: wrapper.scrollWidth - wrapper.clientWidth,
        pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
      };
    });
    if (testInfo.project.name === 'mobile') {
      expect(geometry.display).toBe('block');
      expect(geometry.localOverflow).toBeLessThanOrEqual(0);
      await expect(table.locator('tbody tr').first().locator('.pg-ratings-label')).toHaveText(['Book', 'Rating', 'Date', 'Club']);
    } else {
      expect(geometry.display).toBe('table');
      expect(geometry.width).toBeGreaterThanOrEqual(574);
      expect(geometry.headingLines).toBe(1);
    }
    expect(geometry.pageOverflow).toBeLessThanOrEqual(0);
  });

  test('alert icons occupy a full line box inside the padded surface', async ({ page }) => {
    const club = await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' })
      .locator('.pg-club-card-link').getAttribute('href');
    for (const ink of [false, true]) {
      await page.evaluate(ink => window.updateTheme(ink), ink);
      for (const path of [club + '#members', club + 'config/#general', club + 'config/#preferences', club]) {
        await page.goto(path);
        await page.evaluate(() => document.fonts.ready);
        const icons = await page.locator('.pg-alert > i:visible').evaluateAll(nodes => nodes.map(icon => {
          const surface = icon.parentElement;
          const box = icon.getBoundingClientRect();
          const parent = surface.getBoundingClientRect();
          const style = getComputedStyle(surface);
          return {
            font: getComputedStyle(icon).fontFamily,
            height: box.height,
            size: parseFloat(getComputedStyle(icon).fontSize),
            inset: box.top - parent.top - parseFloat(style.borderTopWidth),
            padding: parseFloat(style.paddingTop),
          };
        }));
        if (path.endsWith('#members')) {
          const banner = await page.locator('.pg-join-code-banner').evaluate(node => {
            const text = node.querySelector('.pg-join-code-copy').getBoundingClientRect();
            const action = node.querySelector('.pg-join-code-menu').getBoundingClientRect();
            return { wrapped: action.top >= text.bottom, textX: text.x, actionX: action.x };
          });
          if (banner.wrapped) expect(Math.abs(banner.actionX - banner.textX)).toBeLessThan(2);
        }
        expect(icons.length).toBeGreaterThan(1);
        for (const icon of icons) {
          expect(icon.font).toContain('Font Awesome');
          expect(icon.height).toBeGreaterThanOrEqual(icon.size - 1);
          expect(icon.inset).toBeGreaterThanOrEqual(icon.padding - 1);
        }
        await expectNoOverflow(page);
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
    await openNavigation(page);
    await expect(page.locator('.pg-sidebar-person:visible .pg-nav-name')).toHaveText(username);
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

  test('navigation traps focus and Escape restores its opener', async ({ page }) => {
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
