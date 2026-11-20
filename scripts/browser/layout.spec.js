const { test, expect } = require('@playwright/test');

async function settled(page) {
  await page.evaluate(() => document.fonts.ready);
  await page.waitForFunction(() => document.getAnimations().every(animation =>
    animation.playState !== 'running' || animation.effect.getComputedTiming().iterations === Infinity));
}

async function geometry(page) {
  await settled(page);
  return page.evaluate(() => {
    const box = node => {
      const r = node.getBoundingClientRect();
      return { x: r.x, y: r.y, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
    };
    return {
      overflow: document.documentElement.scrollWidth - innerWidth,
      body: parseFloat(getComputedStyle(document.body).fontSize),
      title: document.querySelector('h1') ? parseFloat(getComputedStyle(document.querySelector('h1')).fontSize) : null,
      fields: [...document.querySelectorAll('.pg-input, .pg-select, .pg-textarea, .pg-file-input')]
        .filter(node => node.getBoundingClientRect().height > 0)
        .map(node => ({ ...box(node), font: parseFloat(getComputedStyle(node).fontSize) })),
    };
  });
}

test.describe('application typography and task layout', () => {
  let cookies;
  test.beforeAll(async ({ browser, baseURL }) => {
    if (!process.env.PG_DEMO_USERNAME || !process.env.PG_DEMO_PASSWORD) {
      throw new Error('Set demo credentials from src/demo/auth.py.');
    }
    const page = await browser.newPage();
    const pending = new Set();
    page.on('request', request => {
      if (request.url().startsWith(baseURL) && !request.url().includes('django-browser-reload') &&
          !request.url().includes('__reload__')) pending.add(request);
    });
    for (const event of ['requestfinished', 'requestfailed']) page.on(event, request => pending.delete(request));
    await page.goto(baseURL + '/accounts/login/');
    await settled(page);
    await expect.poll(() => pending.size).toBe(0);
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

  test('clubs and current reading precede onboarding in visual and document order', async ({ page }) => {
    for (const width of [1440, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 1000 });
      for (const ink of [false, true]) {
        await page.evaluate(ink => window.updateTheme(ink), ink);
        await settled(page);
        const layout = await page.evaluate(() => {
          const clubs = [...document.querySelectorAll('.pg-club-card:has(.pg-club-card-link):not(.pg-action-card)')];
          const onboarding = document.querySelector('.pg-dashboard-onboarding');
          return {
            bottom: Math.max(...clubs.map(node => node.getBoundingClientRect().bottom)),
            actionTop: onboarding.getBoundingClientRect().top,
            before: clubs.every(node => Boolean(node.compareDocumentPosition(onboarding) & Node.DOCUMENT_POSITION_FOLLOWING)),
            reading: clubs.some(node => node.querySelector('.pg-club-book')),
            badges: document.querySelectorAll('.pg-notification-bare .pg-notification-count').length,
          };
        });
        expect(layout.before).toBe(true);
        expect(layout.reading).toBe(true);
        expect(layout.badges).toBeGreaterThan(0);
        expect(layout.actionTop).toBeGreaterThan(layout.bottom);
        const rendered = await geometry(page);
        expect(rendered.overflow).toBeLessThanOrEqual(0);
        expect(rendered.body).toBe(16);
        expect(rendered.title).toBeGreaterThanOrEqual(28);
        expect(rendered.title).toBeLessThanOrEqual(width >= 768 ? 40 : 32);
      }
    }
  });

  for (const width of [1440, 768, 390, 320]) {
    for (const screen of ['dashboard', 'profile', 'create', 'admin', 'meeting', 'add']) {
      test(`${screen} fields render at 16px with full native targets at ${width}px`, async ({ page }) => {
        const club = await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' })
          .locator('.pg-club-card-link').getAttribute('href');
        const paths = { dashboard: '/', profile: '/accounts/profile/', create: '/book-clubs/create/',
          admin: club + '#admin', meeting: club + 'meetings/create/', add: club + 'books/add/' };
        await page.setViewportSize({ width, height: 1000 });
        const response = await page.goto(paths[screen]);
        expect(response.status()).toBe(200);
        await expect(page.getByRole('heading', { name: "You're Offline", exact: true })).toHaveCount(0);
        for (const ink of [false, true]) {
          await page.evaluate(ink => window.updateTheme(ink), ink);
          const rendered = await geometry(page);
          expect(rendered.fields.length).toBeGreaterThan(0);
          for (const field of rendered.fields) {
            expect(field.font).toBe(16);
            expect(field.height).toBeGreaterThanOrEqual(43);
          }
          expect(rendered.overflow).toBeLessThanOrEqual(0);
          if (rendered.title !== null) expect(rendered.title).toBeLessThanOrEqual(40);
          if (screen === 'admin') {
            const select = await page.locator('select[name="current_book"]').boundingBox();
            const save = await page.locator('.pg-admin-screen').getByRole('button', { name: 'Save', exact: true }).boundingBox();
            if (Math.abs(save.y - select.y) < 1) {
              expect(save.x).toBeGreaterThanOrEqual(select.x + select.width);
            } else {
              expect(save.y).toBeGreaterThanOrEqual(select.y + select.height);
              expect(save.x).toBeGreaterThanOrEqual(select.x);
            }
            expect(save.x + save.width).toBeLessThanOrEqual(width);
            expect(save.height).toBeLessThanOrEqual(45);
          }
        }
      });
    }
  }

  test('book information sits beside ratings on wide screens and stacks on phones', async ({ page }) => {
    const club = await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' })
      .locator('.pg-club-card-link').getAttribute('href');
    await page.goto(club + '#overview');
    await page.getByRole('link', { name: 'View Book', exact: true }).first().click();
    for (const width of [1440, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 1000 });
      for (const ink of [false, true]) {
        await page.evaluate(ink => window.updateTheme(ink), ink);
        await settled(page);
        const layout = await page.locator('.pg-book-screen').evaluate(node => {
          const info = node.querySelector('.pg-book-info').getBoundingClientRect();
          const ratings = node.querySelector('.pg-book-ratings').getBoundingClientRect();
          return { info: { x: info.x, y: info.y, right: info.right, bottom: info.bottom },
            ratings: { x: ratings.x, y: ratings.y }, width: node.getBoundingClientRect().width };
        });
        if (width >= 1024) {
          expect(layout.ratings.x).toBeGreaterThan(layout.info.right);
          expect(Math.abs(layout.ratings.y - layout.info.y)).toBeLessThan(2);
        } else {
          expect(layout.ratings.y).toBeGreaterThan(layout.info.bottom);
          expect(Math.abs(layout.ratings.x - layout.info.x)).toBeLessThan(2);
        }
        expect((await geometry(page)).overflow).toBeLessThanOrEqual(0);
      }
    }
  });
  test('persisted long names and unrated book controls remain readable and keyboard reachable', async ({ page, browserName }) => {
    test.setTimeout(60000);
    const name = 'Reading Together Across Generations, Continents, Seasons and Unfinished Chapters';
    const title = 'A Reading Room at the End of Every Road: Stories of Belonging, Unfinished Journeys and the People Who Keep Turning the Pages Together Across Generations';
    await page.goto('/book-clubs/create/');
    await page.getByRole('textbox', { name: 'Name', exact: true }).fill(name);
    await page.getByRole('button', { name: 'Create Book Club', exact: true }).click();
    await page.waitForURL(/\/book-clubs\/[\w-]+\/$/);
    const club = page.url();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(name);
    await expect(page.getByText("No action items - you're all caught up!", { exact: true })).toBeVisible();
    await page.goto(club + 'books/add/');
    await page.getByRole('button', { name: 'Or enter book details manually', exact: true }).click();
    await page.getByRole('textbox', { name: 'Title', exact: true }).fill(title);
    await page.getByRole('textbox', { name: 'Author', exact: true }).fill('Alexandra Montgomery-Wellington and the International Collective of Patient Readers');
    await page.getByRole('button', { name: 'Add & Set as Current', exact: true }).click();
    await page.waitForURL(/\/book-clubs\/[\w-]+\/(#books)?$/);
    await page.getByRole('radio', { name: 'This read', exact: true }).check();
    await page.getByRole('link', { name: 'View Book', exact: true }).click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(title);
    for (const width of [1440, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 1000 });
      for (const ink of [false, true]) {
        await page.evaluate(ink => window.updateTheme(ink), ink);
        await settled(page);
        const submit = page.getByRole('button', { name: 'Submit Rating', exact: true });
        const button = await submit.boundingBox();
        const form = await submit.locator('..').boundingBox();
        expect(button.height).toBeGreaterThanOrEqual(43);
        expect(button.height).toBeLessThanOrEqual(45);
        expect(button.x).toBeGreaterThanOrEqual(form.x);
        expect(button.x + button.width).toBeLessThanOrEqual(form.x + form.width + 1);
        await page.locator('.pg-rating input').last().focus();
        // Safari's native full keyboard traversal uses Option-Tab.
        await page.keyboard.press(browserName === 'webkit' ? 'Alt+Tab' : 'Tab');
        await expect(submit).toBeFocused();
        await expect(submit).toBeInViewport();
        expect((await geometry(page)).overflow).toBeLessThanOrEqual(0);
      }
    }
  });

});

test('sign-in uses the large logo and the dashboard uses the compact header', async ({ browser }) => {
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    await page.goto(process.env.PG_BASE_URL || 'http://127.0.0.1:8001');
    await settled(page);
    await expect(page.locator('.pg-app-header')).toHaveCount(0);
    const signedOut = await page.locator('.pg-auth-screen .pg-wordmark:visible').boundingBox();
    await page.getByLabel('Username', { exact: true }).fill(process.env.PG_DEMO_USERNAME);
    await page.getByLabel('Password', { exact: true }).fill(process.env.PG_DEMO_PASSWORD);
    await page.getByRole('button', { name: 'Sign In', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Your Book Clubs' })).toBeVisible();
    await settled(page);
    const signedIn = await page.locator('.pg-app-header .pg-wordmark:visible').boundingBox();
    expect(signedIn.width).toBeLessThan(signedOut.width);
    await page.close();
  }
});
