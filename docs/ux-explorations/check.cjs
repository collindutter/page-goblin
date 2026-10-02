const { chromium, webkit } = require('@playwright/test');
const AxeBuilder = require('@axe-core/playwright').default;
const { mkdirSync, writeFileSync, existsSync } = require('node:fs');
const { resolve, join } = require('node:path');
const { pathToFileURL, fileURLToPath } = require('node:url');
const assert = require('node:assert/strict');

// File URLs keep this check independent of Django, demo data and servers.
const root = __dirname;
const files = ['index', 'task-desk', 'club-cycle', 'personal-library'];
const results = { scope: 'Static prototypes, not production or user research', checks: [], issues: [] };
mkdirSync(join(root, 'images'), { recursive: true });
writeFileSync(join(root, 'validation.json'), `${JSON.stringify({ status: 'running' })}\n`);

async function exerciseJourney(page, file, url) {
  const routes = {
    'task-desk': { start: 'now', ballot: 'ballot', availability: 'availability', rating: 'library', compare: 'compare' },
    'club-cycle': { start: 'read', ballot: 'choose', availability: 'meet', rating: 'book', compare: 'compare' },
    'personal-library': { start: 'reading', ballot: 'ballot', availability: 'gathering', rating: 'book', compare: 'comparison' },
  }[file];
  await page.goto(`${url}#${routes.start}`);
  await page.locator(`a[href="#${routes.ballot}"]:visible`).first().click();
  assert.equal(new URL(page.url()).hash, `#${routes.ballot}`);
  const ballot = page.locator(`#${routes.ballot}`);
  if (file === 'task-desk') {
    const choice = ballot.locator('input[type="radio"]').nth(1);
    await choice.check();
    assert.ok(await choice.isChecked());
  } else if (file === 'club-cycle') {
    const titles = ballot.locator('.ballot-list h3');
    const initial = await titles.allTextContents();
    const handle = ballot.locator('.drag-handle').first();
    await handle.focus();
    await page.keyboard.press('ArrowDown');
    assert.deepEqual(await titles.allTextContents(), [initial[1], initial[0], ...initial.slice(2)]);
  } else {
    const rank = ballot.locator('select').first();
    await rank.selectOption('2');
    assert.ok(await ballot.locator('[role="status"]').isVisible(), 'Duplicate ranks must warn');
    await rank.selectOption('1');
    assert.ok(await ballot.locator('[role="status"]').isHidden());
  }
  const receipt = ballot.locator('summary').filter({ hasText: /Preview.*ballot/ }).first();
  await receipt.click();
  assert.ok(await receipt.evaluate(el => el.parentElement.open));
  await page.locator(`a[href="#${routes.start}"]:not(.skip):visible`).first().click();
  await page.goBack();
  assert.equal(new URL(page.url()).hash, `#${routes.ballot}`);
  await page.goto(`${url}#${routes.availability}`);
  const available = page.locator(`#${routes.availability} input[type="checkbox"]`).first();
  const before = await available.isChecked();
  await available.focus();
  await page.keyboard.press('Space');
  assert.equal(await available.isChecked(), !before);
  await page.goto(`${url}#${routes.rating}`);
  const rating = page.locator(`#${routes.rating}`);
  if (file === 'club-cycle') {
    await rating.locator('input[value="4.5"]').check();
    assert.ok(await rating.locator('input[value="4.5"]').isChecked());
  } else {
    const select = rating.locator('select').first();
    const value = await select.locator('option').filter({ hasText: /^4\.5/ }).first().evaluate(option => option.value);
    await select.selectOption(value);
    assert.equal(await select.inputValue(), value);
  }
  await page.goto(`${url}#${routes.compare}`);
  const comparison = page.locator(`#${routes.compare} input[type="radio"]`).first();
  await comparison.focus();
  await page.keyboard.press('Space');
  assert.ok(await comparison.isChecked());
  await page.goto(`${url}#join`);
  await page.locator('#join-code').fill('MARGIN26');
  assert.equal(await page.locator('#join-code').inputValue(), 'MARGIN26');
  const invitation = page.locator('#join summary').filter({ hasText: /Preview.*invitation/ }).first();
  await invitation.click();
  assert.ok(await invitation.evaluate(el => el.parentElement.open));
}

(async () => {
  for (const [engine, launcher] of Object.entries({ chromium, webkit })) {
    const browser = await launcher.launch();
    try {
      for (const width of [390, 1440]) {
        const context = await browser.newContext({ viewport: { width, height: 1000 }, reducedMotion: 'reduce' });
        const page = await context.newPage();
        page.setDefaultTimeout(5000);
        for (const file of files) {
          const url = pathToFileURL(resolve(root, `${file}.html`)).href;
          const errors = [];
          const onError = error => errors.push(error.message);
          page.on('pageerror', onError);
          await page.goto(url);
          await page.evaluate(() => document.fonts.ready);
          const links = await page.locator('a[href]').evaluateAll(anchors => anchors.map(a => a.href));
          for (const link of links) {
            const target = new URL(link);
            if (target.protocol === 'file:' && !existsSync(fileURLToPath(target))) {
              results.issues.push({ engine, width, file, type: 'missing-file', link });
            }
          }
          const hashes = [...new Set(links.filter(link => link.startsWith(`${url}#`)).map(link => new URL(link).hash))];
          for (const hash of ['', ...hashes]) {
            await page.goto(`${url}${hash}`);
            await page.evaluate(() => document.fonts.ready);
            const geometry = await page.evaluate(hash => ({
              overflow: document.documentElement.scrollWidth > innerWidth + 1,
              targetExists: !hash || !!document.getElementById(decodeURIComponent(hash.slice(1))),
              headings: [...document.querySelectorAll('h1')].filter(el => el.getClientRects().length).map(el => el.textContent.trim()),
            }), hash);
            results.checks.push({ engine, width, file, hash, ...geometry });
            if (geometry.overflow || !geometry.targetExists || !geometry.headings.length) {
              results.issues.push({ engine, width, file, hash, type: 'layout-or-target', ...geometry });
            }
          }
          await page.goto(url);
          await page.evaluate(() => document.fonts.ready);
          if (engine === 'chromium') {
            await page.screenshot({ path: join(root, 'images', `${file}-${width}.png`) });
            const audit = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
            results.checks.push({ engine, width, file, axeViolations: audit.violations.length });
            for (const violation of audit.violations) {
              results.issues.push({ engine, width, file, type: 'axe', id: violation.id,
                impact: violation.impact, nodes: violation.nodes.map(n => ({ target: n.target, summary: n.failureSummary })) });
            }
          }
          if (file !== 'index') {
            try {
              await exerciseJourney(page, file, url);
              results.checks.push({ engine, width, file, journey: 'ballot, duplicate ranks where applicable, confirmation, Back, keyboard availability, half-star rating, keyboard comparison, invitation', passed: true });
            } catch (error) {
              results.issues.push({ engine, width, file, type: 'journey', message: error.message });
            }
          }
          errors.forEach(message => results.issues.push({ engine, width, file, type: 'pageerror', message }));
          page.off('pageerror', onError);
        }
        await context.close();
      }
    } finally {
      await browser.close();
    }
  }
  writeFileSync(join(root, 'validation.json'), `${JSON.stringify(results, null, 2)}\n`);
  console.log(`${results.checks.length} checks; ${results.issues.length} issues. See docs/ux-explorations/validation.json`);
  process.exitCode = results.issues.length ? 1 : 0;
})().catch(error => { console.error(error); process.exitCode = 1; });
