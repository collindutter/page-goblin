const { test, expect } = require('@playwright/test');
const AxeBuilder = require('@axe-core/playwright').default;
const fs = require('fs');
const path = require('path');

async function settled(page) {
  await page.evaluate(() => document.fonts.ready);
  await page.waitForFunction(() => document.getAnimations().every(animation =>
    animation.playState !== 'running' || animation.effect.getComputedTiming().iterations === Infinity));
}

async function matrix(page, name, browserName, inspect) {
  for (const width of [1440, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 1000 });
    for (const ink of [false, true]) {
      await page.evaluate(ink => window.updateTheme(ink), ink);
      await settled(page);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
      await inspect(width);
      if (process.env.PG_SCREENSHOTS && (width !== 320 || ink)) {
        fs.mkdirSync(process.env.PG_SCREENSHOTS, { recursive: true });
        await page.screenshot({ path: path.join(process.env.PG_SCREENSHOTS,
          `${browserName}-${width}-${ink ? 'ink' : 'paper'}-${name}.png`), fullPage: true });
      }
    }
  }
}

async function expectRatingsOrder(page) {
  const rows = await page.locator('.pg-ratings-table tbody tr').evaluateAll(nodes =>
    nodes.map(row => [...row.cells].map(cell => {
      const rect = cell.getBoundingClientRect();
      return { label: cell.querySelector('.pg-ratings-label').textContent,
        top: rect.top, bottom: rect.bottom,
        labelX: cell.children[0].getBoundingClientRect().x,
        contentX: cell.children[1].getBoundingClientRect().x };
    })));
  expect(rows.length).toBeGreaterThan(0);
  for (const cells of rows) {
    expect(cells.map(cell => cell.label)).toEqual(['Book', 'Rating', 'Date', 'Club']);
    for (let i = 1; i < cells.length; i++) {
      expect(cells[i].top).toBeGreaterThanOrEqual(cells[i - 1].bottom - .5);
      expect(Math.abs(cells[i].labelX - cells[0].labelX)).toBeLessThan(1);
      expect(Math.abs(cells[i].contentX - cells[0].contentX)).toBeLessThan(1);
    }
  }
}

async function contrast(page) {
  return page.locator('#availability-grid td:has(button), #availability-grid td:has(div), .pg-availability-selected + span, .pg-availability-unselected + span').evaluateAll(cells => {
    const luminance = color => {
      const rgb = color.match(/[\d.]+/g).slice(0, 3).map(Number).map(value => {
        value /= 255;
        return value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
      });
      return rgb[0] * .2126 + rgb[1] * .7152 + rgb[2] * .0722;
    };
    return cells.map(cell => {
      const foreground = luminance(getComputedStyle(cell.firstElementChild || cell).color);
      let surface = cell;
      while (getComputedStyle(surface).backgroundColor === 'rgba(0, 0, 0, 0)' && surface.parentElement) surface = surface.parentElement;
      const background = luminance(getComputedStyle(surface).backgroundColor);
      return (Math.max(foreground, background) + .05) / (Math.min(foreground, background) + .05);
    });
  });
}

test.describe('responsive navigation data and availability', () => {
  let cookies, admin, member;
  test.beforeAll(async ({ browser, baseURL }) => {
    if (!process.env.PG_DEMO_USERNAME || !process.env.PG_DEMO_PASSWORD) throw new Error('Set demo credentials.');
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
    admin = await page.locator('.pg-club-card').filter({ hasText: 'The Seasoned Readers' })
      .locator('.pg-club-card-link').getAttribute('href');
    member = await page.locator('.pg-club-card:has(.pg-club-card-link)').filter({ hasNotText: 'Admin' }).first()
      .locator('.pg-club-card-link').getAttribute('href');
    cookies = await page.context().cookies();
    await page.close();
  });
  test.beforeEach(async ({ context }) => { await context.addCookies(cookies); });

  for (const role of ['admin', 'member']) {
    test(`${role} club navigation is a coherent native radio group`, async ({ page, browserName }) => {
      await page.goto(role === 'admin' ? admin : member);
      const tabs = page.locator('.pg-club-tabs > input');
      await expect(tabs).toHaveCount(role === 'admin' ? 5 : 4);
      await expect(page.getByRole('radio', { name: 'Overview', exact: true })).toBeChecked();
      await matrix(page, role, browserName, async width => {
        const boxes = await tabs.evaluateAll(nodes => nodes.map(node => {
          const r = node.getBoundingClientRect();
          return { x: r.x, y: r.y, right: r.right, width: r.width, height: r.height,
            type: node.type, name: node.name, bind: node.getAttribute('data-bind'), font: parseFloat(getComputedStyle(node).fontSize) };
        }));
        expect(boxes.every(box => box.type === 'radio' && box.name === 'book_club_tabs' && box.bind === 'activeTab')).toBe(true);
        expect(boxes.every(box => box.height >= 43.99 && box.font >= 13.99), JSON.stringify({ width, boxes })).toBe(true);
        if (width <= 640) {
          const paired = role === 'admin' ? boxes.slice(1) : boxes;
          expect(Math.abs(paired[0].y - paired[1].y)).toBeLessThan(1);
          expect(Math.abs(paired[2].y - paired[3].y)).toBeLessThan(1);
          expect(Math.abs(paired[0].width - paired[1].width)).toBeLessThan(1);
          if (role === 'admin') expect(boxes[0].width).toBeGreaterThan(paired[0].width * 2);
        }
      });
      const books = page.getByRole('radio', { name: 'Books', exact: true });
      await books.focus();
      await page.keyboard.press('Space');
      await expect(books).toBeChecked();
      await expect(page).toHaveURL(/#books$/);
      const meetings = page.getByRole('radio', { name: 'Meetings', exact: true });
      if (browserName === 'chromium') {
        await page.keyboard.press('ArrowRight');
      } else {
        // WebKit club arrows remain an independently recorded limitation, not a pass.
        await meetings.focus();
        await page.keyboard.press('Space');
      }
      await expect(meetings).toBeChecked();
      await expect(page).toHaveURL(/#meetings$/);
      await page.goBack();
      await expect(books).toBeChecked();
      await expect(page.locator('.pg-tab-content:visible')).toHaveCount(1);
      const skip = page.getByRole('link', { name: 'Skip to content', exact: true });
      await skip.focus();
      await skip.press('Enter');
      await expect(page.locator('main')).toBeFocused();
      await expect(books).toBeChecked();
    });
  }

  test('account navigation exposes all destinations without clipped links', async ({ page, browserName }) => {
    await page.goto('/accounts/profile/');
    const links = page.locator('.pg-account-tabs > a');
    await expect(links.filter({ hasText: 'Third-Party Accounts' })).toHaveCount(1);
    await matrix(page, 'account', browserName, async width => {
      const geometry = await links.evaluateAll(nodes => nodes.map(node => {
        const r = node.getBoundingClientRect(), parent = node.parentElement.getBoundingClientRect();
        return { left: r.left - parent.left, right: parent.right - r.right, top: r.top, height: r.height,
          width: node.clientWidth, content: node.scrollWidth };
      }));
      expect(geometry.every(box => box.left >= -1 && box.right >= -1 && box.height >= 44 && box.content <= box.width + 1)).toBe(true);
      if (width <= 640) {
        for (let i = 0; i + 1 < geometry.length; i += 2) {
          expect(Math.abs(geometry[i].top - geometry[i + 1].top)).toBeLessThan(1);
          expect(Math.abs(geometry[i].width - geometry[i + 1].width)).toBeLessThan(1);
          expect(geometry[i + 1].left).toBeGreaterThan(geometry[i].left + geometry[i].width);
        }
        if (geometry.length % 2) {
          const last = geometry.at(-1);
          expect(Math.abs(last.left)).toBeLessThan(1);
          expect(Math.abs(last.right)).toBeLessThan(1);
          expect(last.top).toBeGreaterThan(geometry.at(-2).top);
        }
      }
    });
    const email = page.getByRole('tab', { name: 'Change Email', exact: true });
    await email.focus();
    await email.press('Enter');
    await expect(page).toHaveURL(/\/accounts\/email\/$/);
    await expect(page.getByRole('tab', { name: 'Change Email', exact: true })).toHaveClass(/pg-tab-active/);
  });

  test('ratings retain accessible columns and become labeled readable phone rows', async ({ page, browserName }) => {
    await page.goto('/my-ratings/');
    const table = page.getByRole('table');
    await expect(table.getByRole('columnheader')).toHaveText(['Book', 'Rating', 'Date', 'Club']);
    await expect(table.getByRole('row').first().getByRole('columnheader')).toHaveCount(4);
    await matrix(page, 'ratings', browserName, async width => {
      const geometry = await table.evaluate(node => {
        const r = node.getBoundingClientRect();
        return { display: getComputedStyle(node).display, width: r.width,
          cells: [...node.querySelectorAll('tbody td')].map(cell => ({
            headers: cell.getAttribute('headers'), label: cell.querySelector('.pg-ratings-label').textContent,
            labelDisplay: getComputedStyle(cell.querySelector('.pg-ratings-label')).display,
            content: cell.scrollWidth, width: cell.clientWidth,
          })) };
      });
      expect(geometry.cells.length).toBeGreaterThan(0);
      expect(geometry.cells.every(cell => cell.headers === 'rating-' + cell.label.toLowerCase())).toBe(true);
      if (width <= 640) {
        expect(geometry.display).toBe('block');
        expect(geometry.width).toBeLessThan(width);
        expect(geometry.cells.every(cell => cell.labelDisplay === 'block' && cell.content <= cell.width + 1)).toBe(true);
        await expectRatingsOrder(page);
      } else {
        expect(geometry.display).toBe('table');
        expect(geometry.cells.every(cell => cell.labelDisplay === 'none')).toBe(true);
      }
      if (width === 1440 || width === 390) {
        const result = await new AxeBuilder({ page }).include('.pg-ratings-table')
          .withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
        expect(result.violations.map(issue => ({ id: issue.id, targets: issue.nodes.map(node => node.target) }))).toEqual([]);
      }
    });
  });

  test('empty account and persisted long ratings remain readable', async ({ context, page, browser, browserName, baseURL }) => {
    test.setTimeout(60000);
    // Isolate signup transport from subsequent authenticated route geometry.
    const signupContext = await browser.newContext();
    let accountCookies;
    try {
      const signup = await signupContext.newPage();
      const pending = new Set();
      signup.on('request', request => {
        if (request.url().startsWith(baseURL) && !request.url().includes('django-browser-reload') &&
            !request.url().includes('__reload__')) pending.add(request);
      });
      for (const event of ['requestfinished', 'requestfailed']) signup.on(event, request => pending.delete(request));
      await signup.goto(baseURL + '/accounts/signup/');
      await settled(signup);
      await expect.poll(() => pending.size).toBe(0);
      await signup.locator('input[name="username"]').fill('reading_' + browserName + '_' + Date.now());
      await signup.locator('input[name="email"]').fill('reading-' + Date.now() + '@example.test');
      await signup.locator('input[name="password1"]').fill('Reading-room-49!Native');
      await signup.locator('input[name="password2"]').fill('Reading-room-49!Native');
      await signup.getByRole('button', { name: 'Sign Up', exact: true }).click();
      await signup.waitForURL(baseURL + '/');
      accountCookies = await signupContext.cookies();
    } finally { await signupContext.close(); }
    await context.clearCookies();
    await context.addCookies(accountCookies);
    await page.goto('/');
    await expect(page.locator('.pg-dashboard-section .pg-club-card-link')).toHaveCount(0);
    await matrix(page, 'empty-dashboard', browserName, async () => {
      const order = await page.locator('.pg-dashboard-onboarding').evaluate(node => {
        const ranking = document.querySelector('.pg-dashboard-lower');
        return { before: Boolean(node.compareDocumentPosition(ranking) & Node.DOCUMENT_POSITION_FOLLOWING),
          bottom: node.getBoundingClientRect().bottom, rankingTop: ranking.getBoundingClientRect().top };
      });
      expect(order.before).toBe(true);
      expect(order.bottom).toBeLessThan(order.rankingTop);
      await expect(page.locator('.pg-dashboard-onboarding > a').filter({ hasText: 'Create Club' })).toHaveCount(1);
    });
    await page.goto('/my-ratings/');
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('My Ratings');
    await expect(page.getByRole('heading', { name: 'No Ratings Yet', exact: true })).toBeVisible();
    await matrix(page, 'empty-ratings', browserName, async () => {
      await expect(page.getByRole('table')).toHaveCount(0);
    });
    const name = 'Reading Together Across Generations, Continents, Seasons and Unfinished Chapters';
    const title = 'A Reading Room at the End of Every Road: Stories of Belonging, Unfinished Journeys and the People Who Keep Turning the Pages Together Across Generations';
    await page.goto('/book-clubs/create/');
    await page.getByRole('textbox', { name: 'Name', exact: true }).fill(name);
    await page.getByRole('button', { name: 'Create Book Club', exact: true }).click();
    await page.waitForURL(/\/book-clubs\/[\w-]+\/$/);
    const club = page.url();
    await expect(page.getByText("No action items - you're all caught up!", { exact: true })).toBeVisible();
    await matrix(page, 'empty-long-club', browserName, async () => {
      await expect(page.getByRole('radio', { name: 'Admin', exact: true })).toBeVisible();
    });
    await page.goto(club + 'books/add/');
    await page.getByRole('button', { name: 'Or enter book details manually', exact: true }).click();
    await page.getByRole('textbox', { name: 'Title', exact: true }).fill(title);
    await page.getByRole('textbox', { name: 'Author', exact: true }).fill('Alexandra Montgomery-Wellington and the International Collective of Patient Readers');
    await page.getByRole('button', { name: 'Add & Set as Current', exact: true }).click();
    await page.waitForURL(/\/book-clubs\/[\w-]+\/(#books)?$/);
    await page.getByRole('radio', { name: 'Books', exact: true }).check();
    await page.getByRole('link', { name: 'View Book', exact: true }).click();
    await page.getByRole('radio', { name: '3.5 stars', exact: true }).check();
    await page.getByRole('button', { name: 'Submit Rating', exact: true }).click();
    await expect(page.getByText('You rated this book', { exact: false })).toBeVisible();
    await page.goto('/my-ratings/');
    await expect(page.getByRole('link').filter({ hasText: title })).toBeVisible();
    await expect(page.getByRole('link', { name, exact: true })).toBeVisible();
    await matrix(page, 'long-ratings', browserName, async width => {
      if (width <= 640) {
        const cells = await page.locator('.pg-ratings-table tbody td').evaluateAll(nodes =>
          nodes.map(node => ({ width: node.clientWidth, content: node.scrollWidth })));
        expect(cells.every(cell => cell.content <= cell.width + 1)).toBe(true);
        await expectRatingsOrder(page);
      }
    });
  });

  test('member and join menus stay inside the viewport when actions wrap', async ({ page, browserName }) => {
    await page.goto(admin + '#members');
    await matrix(page, 'member-menus', browserName, async width => {
      for (const details of await page.locator('.pg-list-row details').all()) {
        const summary = details.locator('summary');
        await summary.click();
        const menu = details.locator('.pg-dropdown-content');
        await expect(menu).toBeVisible();
        const bounds = await menu.boundingBox();
        expect(bounds.x).toBeGreaterThanOrEqual(0);
        expect(bounds.x + bounds.width).toBeLessThanOrEqual(width);
        await summary.click();
      }
      const join = page.locator('.pg-join-code-menu');
      await join.locator('summary').click();
      const bounds = await join.locator('.pg-join-code-options').boundingBox();
      expect(bounds.x).toBeGreaterThanOrEqual(0);
      expect(bounds.x + bounds.width).toBeLessThanOrEqual(width);
      await join.locator('summary').click();
    });
  });

  for (const state of ['open', 'scheduled']) {
    test(`${state} availability counts have theme contrast and dependable sticky axes`, async ({ page, browserName }) => {
      await page.goto(admin + (state === 'open' ? '#meetings' : 'proposals/'));
      if (state === 'open') await page.getByRole('link', { name: 'Mark Availability', exact: true }).first().click();
      else await page.getByRole('link', { name: 'View Proposal', exact: true }).first().click();
      await expect(page.locator('#availability-grid')).toBeVisible();
      const grid = page.locator('#availability-grid');
      if (state === 'scheduled') await expect(grid.locator('button[data-datetime]')).toHaveCount(0);
      await matrix(page, `availability-${state}`, browserName, async () => {
        const ratios = await contrast(page);
        expect(ratios.length).toBeGreaterThan(0);
        expect(Math.min(...ratios)).toBeGreaterThanOrEqual(4.5);
        const axes = await grid.evaluate(node => {
          node.scrollLeft = 0; node.scrollTop = 0;
          const header = node.querySelector('thead th'), time = node.querySelector('tbody td');
          const before = { y: header.getBoundingClientRect().y, x: time.getBoundingClientRect().x };
          node.scrollTop = 100; node.scrollLeft = 180;
          return { top: node.scrollTop, left: node.scrollLeft, overflow: node.scrollHeight - node.clientHeight,
            headerDelta: header.getBoundingClientRect().y - before.y,
            timeDelta: time.getBoundingClientRect().x - before.x };
        });
        expect(axes.overflow).toBeGreaterThan(0);
        expect(axes.top).toBeGreaterThan(0);
        expect(Math.abs(axes.headerDelta)).toBeLessThan(2);
        expect(Math.abs(axes.timeDelta)).toBeLessThan(2);
        await grid.evaluate(node => { node.scrollTop = 0; node.scrollLeft = 0; });
      });
      if (state === 'open') {
        const cell = grid.locator('button[data-datetime]').first();
        const slot = await cell.getAttribute('data-datetime');
        const old = await cell.getAttribute('data-level');
        await cell.click();
        await expect(grid.locator(`button[data-datetime="${slot}"]`)).toHaveAttribute('data-level', old === '1' ? '0' : '1');
        await page.reload();
        const changed = grid.locator(`button[data-datetime="${slot}"]`);
        await expect(changed).toHaveAttribute('data-level', old === '1' ? '0' : '1');
        await page.evaluate(() => window.updateTheme(true));
        await settled(page);
        expect(Math.min(...await contrast(page))).toBeGreaterThanOrEqual(4.5);
        await expect(changed.locator('..')).toHaveClass(old === '1' ? /pg-availability-unselected/ : /pg-availability-selected/);
      }
    });
  }
});
