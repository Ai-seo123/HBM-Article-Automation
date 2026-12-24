import test from 'node:test';
import assert from 'node:assert/strict';
import { getHbmBookmarkletUrl, getHbmQaReadOnlyBookmarkletUrl } from './hbmBookmarklet.js';

const API_BASE = 'https://hbm-backend.example.com';

async function runBookmarklet({
  origin = 'https://homebusinessmag.com',
  pathname = '/wp-admin/post-new.php',
  nonce = 'wp_nonce_secret_123',
  promptValue = 'job-1|hbmw_tok_123',
  routes,
}) {
  const alerts = [];
  const calls = [];
  const url = getHbmBookmarkletUrl(API_BASE);
  const bodyCode = url.slice('javascript:'.length);

  const mockFetch = async (reqUrl, opts = {}) => {
    calls.push({ url: String(reqUrl), opts });
    for (const r of routes) {
      const matchUrl = typeof r.match === 'function'
        ? r.match(String(reqUrl), opts)
        : String(reqUrl).includes(r.match) && (!r.method || (opts.method || 'GET').toUpperCase() === r.method);
      if (matchUrl) {
        return typeof r.handle === 'function'
          ? r.handle(String(reqUrl), opts)
          : { ok: true, status: 200, ...r };
      }
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({}),
      arrayBuffer: async () => new ArrayBuffer(0),
    };
  };

  const mockLocation = { origin, pathname };
  const mockWindow = { wpApiSettings: nonce ? { nonce } : {} };
  const mockPrompt = () => promptValue;
  const mockAlert = (msg) => { alerts.push(String(msg)); };

  const asyncRunner = new Function(
    'location',
    'window',
    'prompt',
    'alert',
    'fetch',
    `return ${bodyCode.replace(/;$/, '')}`
  );
  await asyncRunner(mockLocation, mockWindow, mockPrompt, mockAlert, mockFetch);
  return { alerts, calls };
}

test('bookmarklet URL is valid javascript: syntax and not blocked by React', () => {
  const url = getHbmBookmarkletUrl(API_BASE);
  assert.ok(url.startsWith('javascript:'), 'must start with javascript:');
  assert.ok(!url.includes('React has blocked'), 'must not contain React warning');
  assert.ok(url.length < 16384, `bookmarklet length ${url.length} too large`);
  assert.doesNotThrow(() => new Function(url.slice('javascript:'.length)));
});

test('bookmarklet rejects non-HBM origin and missing nonce without calling backend', async () => {
  const badOrigin = await runBookmarklet({ origin: 'https://espialsolutions.com', routes: [] });
  assert.equal(badOrigin.calls.length, 0);
  assert.match(badOrigin.alerts[0], /homebusinessmag\.com/i);

  const noNonce = await runBookmarklet({ nonce: null, routes: [] });
  assert.equal(noNonce.calls.length, 0);
  assert.match(noNonce.alerts[0], /nonce/i);
});

test('happy path uploads binary featured & inline media, verifies meta read-back, and keeps nonces in browser', async () => {
  const payload = {
    title: 'How Smart Systems Work',
    content: '<p>Intro</p><img src="chart1.png" alt="Chart 1" style="max-width: 700px; height: auto;" />',
    slug: 'smart-systems-work',
    excerpt: 'Learn how smart systems work.',
    categories_requested: ['Lending and Loans', 'Featured'],
    allow_category_create: false,
    author_name: 'Shelby Cara',
    tags: [],
    meta: {
      _yoast_wpseo_focuskw: 'smart systems',
      _yoast_wpseo_title: 'Smart Systems Guide',
      _yoast_wpseo_metadesc: 'Learn how smart systems work.',
      _yoast_wpseo_focuskw_synonyms: 'intelligent workflows',
    },
    featured_image_meta: {
      filename: 'hero.jpg',
      content_type: 'image/jpeg',
      alt_text: 'smart systems',
      title: 'How Smart Systems Work',
      caption: '',
    },
    inline_images: [
      { index: 0, filename: 'chart1.png', content_type: 'image/png', alt_text: 'Chart 1' },
    ],
    status: 'draft',
  };

  let createdPostBody = null;
  let statusCompletedBody = null;

  const { alerts, calls } = await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status === 'completed') statusCompletedBody = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({ status: 'creating_draft', draft_payload: payload }) },
      { match: '/wp-json/wp/v2/posts?slug=', method: 'GET', json: async () => [] },
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: '/wp-json/wp/v2/users?per_page=100&search=', method: 'GET', json: async () => ([
        { id: 14, name: 'Shelby Cara', slug: 'shelby-cara' },
        { id: 99, name: 'Shelby Cara Junior', slug: 'shelby-junior' },
      ])},
      { match: '/preflight', method: 'POST', json: async () => ({ ok: true }) },
      { match: '/wp-json/wp/v2/categories?per_page=100&search=Lending', method: 'GET', json: async () => ([
        { id: 42, name: 'Lending and Loans', slug: 'lending-and-loans' },
      ])},
      { match: '/wp-json/wp/v2/categories?per_page=100&search=Featured', method: 'GET', json: async () => ([
        { id: 5, name: 'Featured', slug: 'featured' },
      ])},
      { match: '/api/wp-worker/jobs/job-1/image', method: 'GET', arrayBuffer: async () => new Uint8Array([1, 2, 3]).buffer },
      { match: '/api/wp-worker/jobs/job-1/inline-images/0', method: 'GET', arrayBuffer: async () => new Uint8Array([4, 5, 6]).buffer },
      {
        match: (u, o) => u.endsWith('/wp-json/wp/v2/media') && o.method === 'POST',
        handle: async (_u, opts) => {
          const disp = opts.headers['Content-Disposition'] || '';
          if (disp.includes('hero.jpg')) {
            return { ok: true, status: 201, json: async () => ({ id: 501, source_url: 'https://homebusinessmag.com/wp-content/hero.jpg' }) };
          }
          return { ok: true, status: 201, json: async () => ({ id: 502, source_url: 'https://homebusinessmag.com/wp-content/chart1.png' }) };
        },
      },
      { match: '/wp-json/wp/v2/media/501', method: 'POST', json: async () => ({ id: 501 }) },
      { match: '/wp-json/wp/v2/media/502', method: 'POST', json: async () => ({ id: 502 }) },
      {
        match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST',
        handle: async (_u, opts) => {
          createdPostBody = JSON.parse(opts.body);
          return { ok: true, status: 201, json: async () => ({ id: 226000, status: 'draft', link: 'https://homebusinessmag.com/?p=226000' }) };
        },
      },
      {
        match: '/wp-json/wp/v2/posts/226000?context=edit',
        method: 'GET',
        json: async () => ({
          id: 226000,
          status: 'draft',
          featured_media: 501,
          categories: [42, 5],
          author: 14,
          meta: { _yoast_wpseo_focuskw: 'smart systems' }, // 3 keys stripped by WP REST!
        }),
      },
    ],
  });

  // Verify backend requests never received cookies or WP nonce
  for (const c of calls.filter(x => x.url.startsWith(API_BASE))) {
    assert.notEqual(c.opts.credentials, 'same-origin');
    assert.equal((c.opts.headers || {})['X-WP-Nonce'], undefined);
  }

  assert.equal(createdPostBody.status, 'draft');
  assert.deepEqual(createdPostBody.categories, [42, 5]);
  assert.equal(createdPostBody.author, 14);
  assert.equal(createdPostBody.featured_media, 501);
  assert.ok(createdPostBody.content.includes('https://homebusinessmag.com/wp-content/chart1.png'));
  assert.ok(createdPostBody.content.includes('max-width: 700px'));

  assert.equal(statusCompletedBody.wp_post_id, 226000);
  assert.equal(statusCompletedBody.featured_media_id, 501);
  assert.equal(statusCompletedBody.author_id, 14);
  assert.equal(statusCompletedBody.verification.seo_metadata_saved, false);
  assert.deepEqual(statusCompletedBody.verification.dropped_meta_keys, [
    '_yoast_wpseo_title',
    '_yoast_wpseo_metadesc',
    '_yoast_wpseo_focuskw_synonyms',
  ]);
  assert.equal(statusCompletedBody.verification.yoast_meta_fields._yoast_wpseo_focuskw.saved, true);
  assert.equal(statusCompletedBody.verification.yoast_analysis_refreshed, false);
  assert.equal(statusCompletedBody.verification.inline_images_uploaded, 1);
  assert.match(alerts[0], /Post ID: 226000/);
  assert.match(alerts[0], /stripped\/rejected Yoast meta keys/i);
});

test('missing category fails without silent fallback when creation not authorized', async () => {
  let postCalled = false;
  let createCatCalled = false;
  let failedStatus = null;

  const { alerts } = await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status === 'failed') failedStatus = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({
        status: 'creating_draft',
        draft_payload: {
          title: 'Test',
          content: '<p>Hi</p>',
          categories_requested: ['NonExistentCat'],
          allow_category_create: false,
          status: 'draft',
        },
      })},
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: '/wp-json/wp/v2/categories?per_page=100', method: 'GET', json: async () => [] },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/categories') && o.method === 'POST', handle: async () => {
        createCatCalled = true;
        return { ok: true, status: 201, json: async () => ({ id: 99 }) };
      }},
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST', handle: async () => {
        postCalled = true;
        return { ok: true, status: 201, json: async () => ({ id: 1 }) };
      }},
    ],
  });

  assert.equal(createCatCalled, false);
  assert.equal(postCalled, false);
  assert.match(failedStatus.error_message, /creation not authorized/i);
  assert.match(alerts[0], /NonExistentCat/);
});

test('missing or ambiguous author aborts cleanly instead of defaulting', async () => {
  let postCalled = false;
  let failedStatus = null;

  await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status === 'failed') failedStatus = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({
        status: 'creating_draft',
        draft_payload: {
          title: 'Author Test',
          content: '<p>Hi</p>',
          author_name: 'Exact Author Name',
          status: 'draft',
        },
      })},
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: '/wp-json/wp/v2/users?per_page=100', method: 'GET', json: async () => ([
        { id: 1, name: 'Different Author', slug: 'different-author' },
      ])},
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST', handle: async () => {
        postCalled = true;
        return { ok: true, status: 201, json: async () => ({ id: 1 }) };
      }},
    ],
  });

  assert.equal(postCalled, false);
  assert.match(failedStatus.error_message, /author not found/i);
});

test('draft-only guard attempts safe revert to draft and fails critically if revert cannot be confirmed', async () => {
  let statusReport = null;
  let revertCalled = false;

  const { alerts } = await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status !== 'logged_in') statusReport = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({
        status: 'creating_draft',
        draft_payload: { title: 'Draft Recovery', content: '<p>Body</p>', status: 'draft' },
      })},
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST', json: async () => ({
        id: 226001, status: 'draft',
      })},
      { match: '/wp-json/wp/v2/posts/226001?context=edit', method: 'GET', json: async () => ({
        id: 226001, status: 'publish', // Non-draft read-back triggers recovery, then stays publish -> critical fail
      })},
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts/226001') && o.method === 'POST', handle: async (_u, opts) => {
        revertCalled = JSON.parse(opts.body).status === 'draft';
        return { ok: true, status: 200, json: async () => ({ id: 226001, status: 'publish' }) };
      }},
    ],
  });

  assert.equal(revertCalled, true);
  assert.equal(statusReport.status, 'failed');
  assert.equal(statusReport.verification.draft_recovery_attempted, true);
  assert.equal(statusReport.verification.draft_recovery_succeeded, false);
  assert.match(alerts[0], /CRITICAL Security Violation/i);
});

test('featured image upload failure aborts before creating WordPress post', async () => {
  let postCalled = false;
  let failedReport = null;

  await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status === 'failed') failedReport = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({
        status: 'creating_draft',
        draft_payload: {
          title: 'Media Fail',
          content: '<p>Body</p>',
          featured_image_meta: { filename: 'hero.jpg', content_type: 'image/jpeg', alt_text: 'test' },
          status: 'draft',
        },
      })},
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: '/api/wp-worker/jobs/job-1/image', method: 'GET', arrayBuffer: async () => new Uint8Array([1, 2, 3]).buffer },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/media') && o.method === 'POST', status: 403, ok: false, json: async () => ({}) },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST', handle: async () => {
        postCalled = true;
        return { ok: true, status: 201, json: async () => ({ id: 1 }) };
      }},
    ],
  });

  assert.equal(postCalled, false);
  assert.match(failedReport.error_message, /featured image upload failed/i);
});

test('slug or title duplicate conflict in WP preflight aborts before media upload or post creation', async () => {
  let mediaCalled = false;
  let postCalled = false;
  let failedReport = null;

  await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status === 'failed') failedReport = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({
        status: 'creating_draft',
        draft_payload: {
          title: 'Existing Post Title',
          slug: 'existing-slug',
          content: '<p>Body</p>',
          featured_image_meta: { filename: 'hero.jpg', content_type: 'image/jpeg' },
          status: 'draft',
        },
      })},
      { match: '/wp-json/wp/v2/posts?slug=', method: 'GET', json: async () => ([
        { id: 225087, status: 'draft', slug: 'existing-slug', link: 'https://homebusinessmag.com/?p=225087' },
      ])},
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/media') && o.method === 'POST', handle: async () => { mediaCalled = true; return { ok: true, status: 201, json: async () => ({ id: 1 }) }; } },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST', handle: async () => { postCalled = true; return { ok: true, status: 201, json: async () => ({ id: 2 }) }; } },
    ],
  });

  assert.equal(mediaCalled, false);
  assert.equal(postCalled, false);
  assert.match(failedReport.error_message, /225087/);
});

test('successful safe revert to draft completes with recovery flags verified', async () => {
  let completedReport = null;
  let readCount = 0;

  await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status === 'completed') completedReport = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({
        status: 'creating_draft',
        draft_payload: { title: 'Revert Success', content: '<p>Body</p>', status: 'draft' },
      })},
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST', json: async () => ({ id: 226002, status: 'draft' }) },
      { match: '/wp-json/wp/v2/posts/226002?context=edit', method: 'GET', handle: async () => {
        readCount += 1;
        return { ok: true, status: 200, json: async () => ({ id: 226002, status: readCount === 1 ? 'publish' : 'draft', link: 'https://homebusinessmag.com/?p=226002' }) };
      }},
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts/226002') && o.method === 'POST', json: async () => ({ id: 226002, status: 'draft' }) },
    ],
  });

  assert.equal(readCount, 2);
  assert.equal(completedReport.status, 'completed');
  assert.equal(completedReport.wp_post_status, 'draft');
  assert.equal(completedReport.verification.draft_recovery_attempted, true);
  assert.equal(completedReport.verification.draft_recovery_succeeded, true);
});

test('author lookup matches WP display_name with comma designation and low-ID fallback without guessing on ambiguity', async () => {
  let createdPostBody = null;
  let completedBody = null;

  await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status === 'completed') completedBody = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({
        status: 'creating_draft',
        draft_payload: {
          title: 'SEIS Guide',
          content: '<p>Body</p>',
          author_name: 'Richard Henderson',
          status: 'draft',
        },
      })},
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: '/wp-json/wp/v2/users?per_page=100&orderby=id&order=asc', method: 'GET', json: async () => ([
        { id: 5, name: 'Richard Henderson, Publisher of Home Business Magazine', slug: 'publisherhomebusinessmag-com' },
      ])},
      { match: '/wp-json/wp/v2/users?per_page=100&search=', method: 'GET', json: async () => [] },
      { match: '/preflight', method: 'POST', json: async () => ({ ok: true }) },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST', handle: async (_u, opts) => {
        createdPostBody = JSON.parse(opts.body);
        return { ok: true, status: 201, json: async () => ({ id: 226003, status: 'draft', author: 5 }) };
      }},
      { match: '/wp-json/wp/v2/posts/226003?context=edit', method: 'GET', json: async () => ({
        id: 226003, status: 'draft', author: 5, link: 'https://homebusinessmag.com/?p=226003',
      })},
    ],
  });

  assert.equal(createdPostBody.author, 5);
  assert.equal(createdPostBody.status, 'draft');
  assert.equal(completedBody.author_id, 5);
  assert.equal(completedBody.verification.author_verified, true);
});

test('author lookup rejects ambiguous comma-designation matches without fallback', async () => {
  let postCalled = false;
  let failedReport = null;

  await runBookmarklet({
    routes: [
      { match: '/status', method: 'POST', handle: async (_u, opts) => {
        const b = JSON.parse(opts.body);
        if (b.status === 'failed') failedReport = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }},
      { match: '/poll', method: 'GET', json: async () => ({
        status: 'creating_draft',
        draft_payload: { title: 'Ambiguous Author', content: '<p>Body</p>', author_name: 'Jane Doe', status: 'draft' },
      })},
      { match: '/wp-json/wp/v2/posts?search=', method: 'GET', json: async () => [] },
      { match: '/wp-json/wp/v2/users?per_page=100&search=', method: 'GET', json: async () => ([
        { id: 10, name: 'Jane Doe, Editor', slug: 'jane-1' },
        { id: 11, name: 'Jane Doe, Contributor', slug: 'jane-2' },
      ])},
      { match: '/preflight', method: 'POST', json: async () => ({ ok: true }) },
      { match: (u, o) => u.endsWith('/wp-json/wp/v2/posts') && o.method === 'POST', handle: async () => {
        postCalled = true;
        return { ok: true, status: 201, json: async () => ({ id: 1 }) };
      }},
    ],
  });

  assert.equal(postCalled, false);
  assert.match(failedReport.error_message, /Ambiguous WordPress author matches/i);
});

test('duplicate slug and title preflight strictly blocks draft creation for both localhost and production API bases', async () => {
  for (const targetApiBase of ['http://localhost:8000', 'https://hbm-article-automation.onrender.com']) {
    const bmUrl = getHbmBookmarkletUrl(targetApiBase);
    const bodyCode = bmUrl.slice('javascript:'.length);
    let preflightBody = null;
    let failedReport = null;
    let postCreated = false;
    const alerts = [];

    const mockFetch = async (reqUrl, opts = {}) => {
      const u = String(reqUrl);
      const m = (opts.method || 'GET').toUpperCase();
      if (u.includes('/status') && m === 'POST') {
        const b = JSON.parse(opts.body);
        if (b.status === 'failed') failedReport = b;
        return { ok: true, status: 200, json: async () => ({ status: b.status }) };
      }
      if (u.includes('/poll')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: 'creating_draft',
            draft_payload: {
              title: 'Duplicate Protection Check',
              slug: 'duplicate-protection-check',
              content: '<p>Body</p>',
              status: 'draft',
            },
          }),
        };
      }
      if (u.includes('/wp-json/wp/v2/posts?slug=')) {
        return { ok: true, status: 200, json: async () => ([{ id: 225254, status: 'draft', slug: 'duplicate-protection-check', link: 'https://homebusinessmag.com/?p=225254' }]) };
      }
      if (u.includes('/wp-json/wp/v2/posts?search=')) return { ok: true, status: 200, json: async () => [] };
      if (u.includes('/preflight') && m === 'POST') {
        preflightBody = JSON.parse(opts.body);
        return { ok: true, status: 200, json: async () => ({ ok: true }) };
      }
      if (u.endsWith('/wp-json/wp/v2/posts') && m === 'POST') {
        postCreated = true;
        return { ok: true, status: 201, json: async () => ({ id: 226010, status: 'draft' }) };
      }
      return { ok: true, status: 200, json: async () => ({}) };
    };

    const asyncRunner = new Function('location', 'window', 'prompt', 'alert', 'fetch', `return ${bodyCode.replace(/;$/, '')}`);
    await asyncRunner(
      { origin: 'https://homebusinessmag.com', pathname: '/wp-admin/post-new.php' },
      { wpApiSettings: { nonce: 'wp_nonce_123' } },
      () => 'job-dup|tok_dup',
      (msg) => alerts.push(String(msg)),
      mockFetch,
    );

    assert.equal(postCreated, false, `Expected post creation blocked for ${targetApiBase}`);
    assert.equal(preflightBody.duplicate_check_verified, true);
    assert.equal(preflightBody.slug_conflicts[0].id, 225254);
    assert.equal(failedReport.status, 'failed');
    assert.match(failedReport.error_message, /Duplicate article or slug detected on HomeBusinessMag \(Post #225254/i);
    assert.match(alerts[0], /Duplicate article or slug detected/i);
  }
});

test('read-only QA bookmarklet uses strictly GET requests on HBM, keeps nonces in browser, and loads drafts + snapshot', async () => {
  const qaUrl = getHbmQaReadOnlyBookmarkletUrl(API_BASE);
  assert.ok(qaUrl.startsWith('javascript:'));
  assert.ok(!qaUrl.includes('React has blocked'));
  const bodyCode = qaUrl.slice('javascript:'.length);
  const calls = [];
  const alerts = [];
  let submittedDrafts = null;
  let submittedSnapshot = null;

  const mockFetch = async (reqUrl, opts = {}) => {
    const u = String(reqUrl);
    const m = (opts.method || 'GET').toUpperCase();
    calls.push({ url: u, method: m, opts });

    if (u.startsWith('https://homebusinessmag.com')) {
      assert.equal(m, 'GET', `Write method ${m} attempted on HBM: ${u}`);
    }

    if (u.includes('/wp-json/wp/v2/posts?status=draft')) {
      return {
        ok: true,
        status: 200,
        json: async () => ([
          { id: 225559, title: { raw: 'Newest Draft' }, slug: 'newest-draft', status: 'draft', author: 5, featured_media: 0 },
          { id: 225546, title: { raw: 'Free Video Templates' }, slug: 'free-video-templates', status: 'draft', author: 5, featured_media: 901 },
        ]),
      };
    }
    if (u.includes('/wp-json/wp/v2/posts/225546?context=edit')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 225546,
          title: { raw: 'Free Video Templates' },
          content: { raw: '<h2><strong>Part 1</strong></h2><p>Body paragraph.</p>' },
          excerpt: { raw: 'Summary excerpt here.' },
          status: 'draft',
          slug: 'free-video-templates',
          link: 'https://homebusinessmag.com/?p=225546',
          author: 5,
          featured_media: 901,
          categories: [44],
          tags: [],
          meta: { _yoast_wpseo_focuskw: 'video templates' },
        }),
      };
    }
    if (u.includes('/wp-json/wp/v2/users/5')) {
      return { ok: true, status: 200, json: async () => ({ id: 5, name: 'Richard Henderson', slug: 'publisherhomebusinessmag-com' }) };
    }
    if (u.includes('/wp-json/wp/v2/media/901?context=edit')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 901,
          source_url: 'https://homebusinessmag.com/wp-content/uploads/hero.jpg',
          alt_text: 'video templates',
          title: { rendered: 'Hero Image' },
          caption: { rendered: '' },
          media_details: { width: 1000, height: 667, filesize: 52000 },
        }),
      };
    }
    if (u.includes('/wp-json/wp/v2/categories?per_page=100')) {
      return { ok: true, status: 200, json: async () => ([{ id: 44, name: 'YouTube', slug: 'youtube' }]) };
    }
    if (u.includes('/wp-json/wp/v2/posts?search=') || u.includes('/wp-json/wp/v2/posts?slug=')) {
      return { ok: true, status: 200, json: async () => [] };
    }
    if (u.includes('/api/qa/hbm-session/qa-1/drafts') && m === 'POST') {
      submittedDrafts = JSON.parse(opts.body);
      return { ok: true, status: 200, json: async () => ({ success: true, count: 2 }) };
    }
    if (u.includes('/api/qa/hbm-session/qa-1/snapshot') && m === 'POST') {
      submittedSnapshot = JSON.parse(opts.body);
      return { ok: true, status: 200, json: async () => ({ success: true, post_id: 225546 }) };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  };

  const asyncRunner = new Function('location', 'window', 'prompt', 'alert', 'fetch', `return ${bodyCode.replace(/;$/, '')}`);
  await asyncRunner(
    { origin: 'https://homebusinessmag.com', pathname: '/wp-admin/edit.php' },
    { wpApiSettings: { nonce: 'wp_nonce_secret_qa' } },
    () => 'qa-1|hbmqa_tok_123|225546',
    (msg) => alerts.push(String(msg)),
    mockFetch,
  );

  // Verify zero cookies or WP nonces ever reached backend
  for (const c of calls.filter(x => x.url.startsWith(API_BASE))) {
    assert.notEqual(c.opts.credentials, 'same-origin');
    assert.equal((c.opts.headers || {})['X-WP-Nonce'], undefined);
    assert.ok(!c.opts.body.includes('wp_nonce_secret_qa'));
  }

  assert.equal(submittedDrafts.drafts.length, 2);
  assert.equal(submittedSnapshot.post_id, 225546);
  assert.equal(submittedSnapshot.author_data.name, 'Richard Henderson');
  assert.equal(submittedSnapshot.media_data.media_details.width, 1000);
  assert.equal(submittedSnapshot.duplicate_preflight.verified, true);
  assert.match(alerts[0], /Post #225546 \(0 WordPress writes\)/);
});

test('read-only QA bookmarklet rejects non-HBM origins, subdomains, and missing nonce', async () => {
  const qaUrl = getHbmQaReadOnlyBookmarkletUrl(API_BASE);
  const bodyCode = qaUrl.slice('javascript:'.length);
  const asyncRunner = new Function('location', 'window', 'prompt', 'alert', 'fetch', `return ${bodyCode.replace(/;$/, '')}`);

  for (const badOrigin of ['https://sub.homebusinessmag.com', 'https://espialsolutions.com', 'http://homebusinessmag.com']) {
    const calls = [];
    const alerts = [];
    await asyncRunner(
      { origin: badOrigin, pathname: '/wp-admin/edit.php' },
      { wpApiSettings: { nonce: 'n' } },
      () => 'qa-1|tok',
      (msg) => alerts.push(String(msg)),
      async (u) => { calls.push(u); return { ok: true }; },
    );
    assert.equal(calls.length, 0);
    assert.match(alerts[0], /Run this Read-Only QA bookmarklet/i);
  }
});

test('read-only QA bookmarklet rejects bookmarklet URLs, empty segments, wrong token prefix, and invalid post IDs before any network calls', async () => {
  const qaUrl = getHbmQaReadOnlyBookmarkletUrl(API_BASE);
  const bodyCode = qaUrl.slice('javascript:'.length);
  const asyncRunner = new Function('location', 'window', 'prompt', 'alert', 'fetch', `return ${bodyCode.replace(/;$/, '')}`);

  const invalidCases = [
    { input: qaUrl, pattern: /Read-Only QA Bookmarklet URL instead of the One-Time QA Code/i },
    { input: 'no-pipe-here', pattern: /Invalid QA Code format/i },
    { input: 'qa-1||225546', pattern: /Session ID or token is missing/i },
    { input: '|hbmqa_tok_123', pattern: /Session ID or token is missing/i },
    { input: 'job-1|wpw_worker_secret_token', pattern: /Invalid QA Code token prefix/i },
    { input: 'qa-1|hbmqa_tok_123|not-a-number', pattern: /Invalid Post ID in QA Code/i },
    { input: 'qa-1|hbmqa_tok_123|0', pattern: /Invalid Post ID in QA Code/i },
    { input: 'qa-1|hbmqa_tok_123|225546|extra', pattern: /Invalid QA Code format/i },
  ];

  for (const tc of invalidCases) {
    const calls = [];
    const alerts = [];
    await asyncRunner(
      { origin: 'https://homebusinessmag.com', pathname: '/wp-admin/edit.php' },
      { wpApiSettings: { nonce: 'n' } },
      () => tc.input,
      (msg) => alerts.push(String(msg)),
      async (u) => { calls.push(u); return { ok: true }; },
    );
    assert.equal(calls.length, 0, `Expected 0 network calls for input: ${tc.input}`);
    assert.equal(alerts.length, 1);
    assert.match(alerts[0], tc.pattern);
  }
});

test('bookmarklet supports delayed payload delivery beyond 60 polls (Stage 8 manual wait) and handles refreshed token 401 cleanly', async () => {
  const url = getHbmBookmarkletUrl(API_BASE);
  const bodyCode = url.slice('javascript:'.length);
  let pollCount = 0;
  let fakeNow = 1000000;
  let createdPostCount = 0;
  const alerts = [];

  const mockFetch = async (reqUrl, opts = {}) => {
    const u = String(reqUrl);
    const m = (opts.method || 'GET').toUpperCase();
    if (u.includes('/status') && m === 'POST') return { ok: true, status: 200, json: async () => ({ status: 'ok' }) };
    if (u.includes('/poll')) {
      pollCount += 1;
      // Delay payload until poll #75 (~3+ minutes elapsed, well beyond old 60-poll limit)
      if (pollCount < 75) {
        return { ok: true, status: 200, json: async () => ({ status: 'logged_in', draft_payload: null }) };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: 'creating_draft',
          draft_payload: { title: 'Delayed Stage 8 Draft', content: '<p>Ready</p>', status: 'draft' },
        }),
      };
    }
    if (u.includes('/wp-json/wp/v2/posts?search=')) return { ok: true, status: 200, json: async () => [] };
    if (u.includes('/preflight') && m === 'POST') return { ok: true, status: 200, json: async () => ({ ok: true }) };
    if (u.endsWith('/wp-json/wp/v2/posts') && m === 'POST') {
      createdPostCount += 1;
      return { ok: true, status: 201, json: async () => ({ id: 225800, status: 'draft' }) };
    }
    if (u.includes('/wp-json/wp/v2/posts/225800?context=edit')) {
      return { ok: true, status: 200, json: async () => ({ id: 225800, status: 'draft', link: 'https://homebusinessmag.com/?p=225800' }) };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  };

  const mockSetTimeout = (cb, ms) => { fakeNow += ms; cb(); return 1; };
  const mockDate = { now: () => fakeNow };

  const asyncRunner = new Function(
    'location', 'window', 'prompt', 'alert', 'fetch', 'setTimeout', 'Date',
    `return ${bodyCode.replace(/;$/, '')}`
  );
  await asyncRunner(
    { origin: 'https://homebusinessmag.com', pathname: '/wp-admin/post-new.php' },
    { wpApiSettings: { nonce: 'wp_nonce_123' } },
    () => 'job-delayed|hbmw_tok_1',
    (msg) => alerts.push(String(msg)),
    mockFetch,
    mockSetTimeout,
    mockDate,
  );

  assert.equal(pollCount, 75);
  assert.equal(createdPostCount, 1);
  assert.match(alerts[0], /Post ID: 225800/);

  // Also confirm 401 after token refresh prompts user cleanly to rerun with fresh One-Time Code
  const alerts401 = [];
  await asyncRunner(
    { origin: 'https://homebusinessmag.com', pathname: '/wp-admin/post-new.php' },
    { wpApiSettings: { nonce: 'wp_nonce_123' } },
    () => 'job-delayed|hbmw_tok_stale',
    (msg) => alerts401.push(String(msg)),
    async (reqUrl, opts = {}) => {
      const u = String(reqUrl);
      if (u.includes('/status')) return { ok: true, status: 200, json: async () => ({ status: 'logged_in' }) };
      if (u.includes('/poll')) return { ok: false, status: 401, json: async () => ({ detail: 'Invalid token' }) };
      return { ok: true, status: 200, json: async () => ({}) };
    },
    mockSetTimeout,
    mockDate,
  );
  assert.match(alerts401[0], /expired or refreshed.*401/i);
});
