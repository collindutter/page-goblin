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
  await page.getByRole('link', { name: 'Sign In', exact: true }).first().click();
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

test.describe('application', () => {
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
      if (name === 'Books') await expect(page.getByRole('heading', { name: 'Current Book', exact: true })).toBeVisible();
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

  test('application contrast and control labels hold in both themes', async ({ page }) => {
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

  test('overview and books separate sections more than their contents', async ({ page }) => {
    await page.locator('.pg-club-card-link').first().click();
    const overview = page.locator('.pg-tab-content:visible .pg-overview-screen');
    await page.evaluate(() => document.fonts.ready);
    const overviewGaps = await overview.evaluate(node => {
      const [agenda, ranking] = node.children;
      const heading = ranking.querySelector('.pg-screen-section-heading');
      const panel = ranking.querySelector('.pg-notification-panel');
      return {
        section: ranking.getBoundingClientRect().top - agenda.getBoundingClientRect().bottom,
        content: panel.getBoundingClientRect().top - heading.getBoundingClientRect().bottom,
        computed: parseFloat(getComputedStyle(node).rowGap),
      };
    });
    expect(overviewGaps.computed).toBe(32);
    expect(overviewGaps.section).toBeGreaterThanOrEqual(30);
    expect(overviewGaps.section).toBeLessThanOrEqual(34);
    expect(overviewGaps.content).toBeGreaterThanOrEqual(10);
    expect(overviewGaps.content).toBeLessThanOrEqual(18);

    await page.getByRole('radio', { name: 'Books', exact: true }).check();
    const books = page.locator('.pg-tab-content:visible .pg-library-screen');
    await page.evaluate(() => document.fonts.ready);
    const bookGaps = await books.evaluate(node => {
      const heading = node.querySelector('.pg-section-row');
      const card = node.querySelector('.pg-current-book-card');
      return {
        content: card.getBoundingClientRect().top - heading.getBoundingClientRect().bottom,
        section: card.nextElementSibling.getBoundingClientRect().top - card.getBoundingClientRect().bottom,
      };
    });
    expect(bookGaps.content).toBeGreaterThanOrEqual(14);
    expect(bookGaps.content).toBeLessThanOrEqual(18);
    expect(bookGaps.section).toBeGreaterThanOrEqual(30);
    expect(bookGaps.section).toBeLessThanOrEqual(34);
  });

  test('book search action aligns with its input rather than the label', async ({ page }) => {
    await page.locator('.pg-club-card').filter({ hasText: 'Admin' }).first().locator('.pg-club-card-link').click();
    await page.getByRole('radio', { name: 'Books', exact: true }).check();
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
    await page.getByRole('radio', { name: 'Members', exact: true }).check();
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

  test('club header renders only one bottom rule', async ({ page }) => {
    await page.locator('.pg-club-card-link').first().click();
    await expect(page.locator('.pg-screen-heading')).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const rules = await page.locator('.pg-screen-heading, .pg-screen-heading > .pg-page-header').evaluateAll(nodes =>
      nodes.map(node => ({ border: parseFloat(getComputedStyle(node).borderBottomWidth), bottom: node.getBoundingClientRect().bottom })));
    expect(rules).toHaveLength(2);
    expect(rules[0].border).toBeGreaterThanOrEqual(1);
    expect(rules[1].border).toBe(0);
    expect(rules[0].bottom - rules[1].bottom).toBeGreaterThan(20);
  });

  test('navigation text starts at the same inset beside icons and club marks', async ({ page }, testInfo) => {
    if (testInfo.project.name === 'mobile') await openNavigation(page);
    const navigation = testInfo.project.name === 'mobile' ? page.getByRole('dialog', { name: 'Navigation' }) : page.locator('.pg-sidebar');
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
