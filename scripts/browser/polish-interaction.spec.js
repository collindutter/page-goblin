const { test, expect } = require('@playwright/test');
const { execFileSync } = require('node:child_process');

// Render the production templates without a server, database, login or real-account changes.
function render(kind) {
  return execFileSync('.venv/bin/python', ['-c', `
import os
os.environ['DJANGO_SETTINGS_MODULE'] = 'page_goblin.settings'
import django
django.setup()
from django.template import engines
from django_cotton.compiler_regex import CottonCompiler
from django.template.loader import render_to_string
kind = '${kind}'
if kind == 'goblin':
    print(render_to_string('core/_pet_goblin_content.html', {'goblin_profile': {'name': 'Goblin'}, 'csrf_token': 'test-token', 'goblin_size_vh': 12, 'books_eaten_count': 0, 'goblin_message': 'Ready to read', 'next_book_to_feed': None}))
elif kind == 'results':
    print(render_to_string('core/_book_search_results.html', {'query': 'Dune', 'results': [{'cover_url': '', 'title': 'Dune', 'author': 'Frank Herbert', 'open_library_key': '/works/OL893415W', 'url': 'https://openlibrary.org/works/OL893415W', 'cover_id': 123, 'page_count': 412, 'first_publish_year': 1965}]}))
else:
    print(engines['django'].from_string(CottonCompiler().process('''<form><c-book-search title_input_id="title" author_input_id="author" url_input_id="url" open_library_key_input_id="key" cover_id_input_id="cover" page_count_input_id="pages" first_publish_year_input_id="year"><input name="title"><input name="url"></c-book-search></form>''')).render({}))
`], { encoding: 'utf8', env: { ...process.env, PYTHONPATH: 'src', POSTHOG_DISABLED: 'true' } });
}

let datastar;
test.beforeAll(async ({ request }) => {
  const response = await request.get('https://cdn.jsdelivr.net/gh/starfederation/datastar@1.0.0-RC.8/bundles/datastar.js');
  expect(response.ok()).toBeTruthy();
  datastar = await response.text();
});

async function mount(page, kind) {
  await page.setContent(`<base href="http://localhost:8000/"><style>.hidden {display:none}</style>${render(kind)}`);
  await page.addScriptTag({ type: 'module', content: datastar });
  await page.waitForTimeout(100);
}

test('polish-interaction goblin keyboard save emits the persisted signal and cancel restores focus', async ({ page }) => {
  const patches = [];
  await page.route('**/pet-goblin/', route => {
    patches.push({ method: route.request().method(), ...route.request().postDataJSON() });
    return route.fulfill({ status: 204 });
  });
  await mount(page, 'goblin');
  const rename = page.getByRole('button', { name: 'Rename goblin' });
  await rename.focus();
  await page.keyboard.press('Enter');
  const input = page.getByRole('textbox', { name: 'Goblin name' });
  await expect(input).toBeFocused();
  await input.fill('  Bookworm  ');
  await input.press('Enter');
  await expect.poll(() => patches.length).toBe(1);
  expect(patches[0].method).toBe('PATCH');
  expect(patches[0].goblinname).toBe('Bookworm');
  await expect(rename).toBeFocused();
  await expect(rename).toContainText('Bookworm');
  await rename.click();
  await input.fill('Discard this');
  await input.press('Escape');
  await expect(rename).toBeFocused();
  await expect(rename).toContainText('Bookworm');
  expect(patches).toHaveLength(1);
  await rename.click();
  await input.fill('');
  await page.getByRole('button', { name: 'Save goblin name' }).click();
  expect(patches).toHaveLength(1);
  await input.fill('Shelf Goblin');
  await page.getByRole('button', { name: 'Save goblin name' }).click();
  await expect.poll(() => patches.length).toBe(2);
  expect(patches[1].goblinname).toBe('Shelf Goblin');
});

test('polish-interaction fast search keeps results visible; keyboard selection and clear preserve form data', async ({ page }) => {
  const results = render('results');
  const queries = [];
  await page.route('**/api/books/search/**', route => {
    queries.push(JSON.parse(new URL(route.request().url()).searchParams.get('datastar')).bookQuery);
    return route.fulfill({
      contentType: 'text/event-stream',
      body: `event: datastar-patch-elements\ndata: elements ${results.trim().replace(/\n/g, '\ndata: elements ')}\n\nevent: datastar-patch-signals\ndata: signals {"isSearching":false}\n\n`,
    });
  });
  await mount(page, 'search');
  const query = page.getByRole('textbox', { name: 'Search for a book' });
  await query.fill('Dune');
  await page.getByRole('button', { name: 'Search for a book', exact: true }).click();
  const result = page.getByRole('button', { name: 'Dune Frank Herbert 1965' });
  await expect(result).toBeVisible();
  expect(queries[0]).toBe('Dune');
  await page.waitForTimeout(300); // Beyond the former input-blur debounce.
  await expect(result).toBeVisible();
  await page.getByRole('button', { name: 'Search for a book', exact: true }).press('Escape');
  await expect(result).not.toBeVisible();
  await expect(query).toBeFocused();
  await query.press('Enter');
  await expect(result).toBeVisible();
  await result.focus();
  await result.press('Enter');
  const clear = page.getByRole('button', { name: 'Clear selected book' });
  await expect(clear).toBeFocused();
  let data = await page.locator('form').evaluate(form => Object.fromEntries(new FormData(form)));
  expect(data).toMatchObject({ title: 'Dune', author: 'Frank Herbert', open_library_key: '/works/OL893415W', cover_id: '123', page_count: '412', first_publish_year: '1965', url: 'https://openlibrary.org/works/OL893415W' });
  await page.getByRole('textbox', { name: 'Book URL (optional)' }).fill('https://example.com/my-book');
  data = await page.locator('form').evaluate(form => Object.fromEntries(new FormData(form)));
  expect(data.url).toBe('https://example.com/my-book');
  await clear.press('Enter');
  await expect(query).toBeFocused();
  data = await page.locator('form').evaluate(form => Object.fromEntries(new FormData(form)));
  expect(data.title).toBe('');
  expect(data.open_library_key).toBe('');
  expect(data).not.toHaveProperty('url');
  await query.fill('Dune');
  await query.press('Enter');
  await expect(result).toBeVisible();
  await result.click();
  await expect(clear).toBeFocused();
  await clear.click();
  await page.getByRole('button', { name: 'Or enter book details manually' }).click();
  const names = await page.locator('form').evaluate(form => [...new FormData(form).keys()]);
  expect(names.filter(name => name === 'title')).toHaveLength(1);
  expect(names.filter(name => name === 'url')).toHaveLength(1);
});
