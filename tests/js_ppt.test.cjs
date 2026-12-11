const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const script = fs.readFileSync('static/js/ppt.js', 'utf8');

async function run(replies) {
    let handler;
    const downloads = [];
    const el = () => ({ hidden: true, textContent: '', value: 0 });
    const ids = {
        'ppt-progress': el(), 'ppt-progress-bar': el(), 'ppt-percent': el(),
        'ppt-download-status': el(), 'ppt-download-error': el(),
    };
    const button = { disabled: false };
    ids['ppt-download-form'] = {
        action: '/ppt/download', reportValidity: () => true, querySelector: () => button,
        addEventListener: (_event, callback) => { handler = callback; },
    };
    const calls = [];
    const context = {
        document: {
            getElementById: (id) => ids[id],
            createElement: () => {
                const link = { click: () => downloads.push(link.href), remove() {} };
                return link;
            },
            body: { appendChild() {} },
        },
        fetch: async (url, options) => {
            calls.push(url);
            const reply = replies.shift();
            return { ok: reply.status < 400, status: reply.status, redirected: false, url,
                json: async () => reply.body };
        },
        FormData: class {}, URL, setTimeout: (fn) => fn(), window: { location: { assign() {} } },
    };
    vm.runInNewContext(script, context);
    await handler({ preventDefault() {} });
    return { downloads, calls, ids, button };
}

test('a queued deck is polled and then downloaded with its summary', async () => {
    const result = await run([
        { status: 202, body: { state: 'queued', percent: 0, status_url: '/jobs/a' } },
        { status: 200, body: { state: 'running', percent: 40, message: 'Writing slides (1 of 3 parts).', status_url: '/jobs/a' } },
        { status: 200, body: { state: 'done', percent: 100, summary: 'Your presentation is ready: 20 slides, 6 images with captions.', status_url: '/jobs/a', download_url: '/jobs/a/download' } },
    ]);
    assert.deepEqual(result.calls, ['/ppt/download', '/jobs/a', '/jobs/a']);
    assert.deepEqual(result.downloads, ['/jobs/a/download']);
    assert.match(result.ids['ppt-download-status'].textContent, /20 slides, 6 images with captions/);
    assert.equal(result.ids['ppt-percent'].textContent, '100%');
    assert.equal(result.button.disabled, false);
});

test('a refused request shows the server message and downloads nothing', async () => {
    const result = await run([{ status: 402, body: { error: 'This needs 6,000 credits and you have 1,000.' } }]);
    assert.deepEqual(result.downloads, []);
    assert.equal(result.ids['ppt-download-error'].hidden, false);
    assert.match(result.ids['ppt-download-error'].textContent, /6,000 credits/);
});

test('a failed job shows its error', async () => {
    const result = await run([
        { status: 202, body: { state: 'queued', percent: 0, status_url: '/jobs/b' } },
        { status: 200, body: { state: 'failed', error: 'The presentation plan was incomplete. Your credits have been returned.', status_url: '/jobs/b' } },
    ]);
    assert.deepEqual(result.downloads, []);
    assert.match(result.ids['ppt-download-error'].textContent, /credits have been returned/);
});
