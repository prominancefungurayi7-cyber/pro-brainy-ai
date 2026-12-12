const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const script = fs.readFileSync('static/js/humanizer.js', 'utf8');

// Runs the client against scripted responses: first the submit reply, then
// one status reply per poll.
async function runJob(submitReply, statusReplies, { dataset } = {}) {
    let submitHandler;
    const downloads = [];
    const assigned = [];
    const fetches = [];
    const elements = {
        'humanizer-form': {
            action: '/humanizer', dataset: dataset || {},
            addEventListener: (_name, handler) => { submitHandler = handler; },
        },
        file: { files: [{ name: 'sample.docx' }] },
        'humanizer-progress': { hidden: true, classList: { add() {}, remove() {} } },
        'humanizer-progress-bar': { value: 0 },
        'humanizer-percent': { textContent: '' },
        'humanizer-progress-status': { textContent: '' },
        'humanizer-submit': { disabled: false, textContent: 'Humanize Text' },
    };
    const replies = [submitReply, ...statusReplies];
    const context = {
        document: {
            getElementById: (id) => elements[id],
            createElement: () => {
                const link = { click: () => downloads.push(link.href), remove() {} };
                return link;
            },
            body: { appendChild() {} },
        },
        fetch: async (url, options) => {
            fetches.push({ url, method: options?.method || 'GET', accept: options?.headers?.Accept });
            const reply = replies.shift();
            if (reply instanceof Error) throw reply;
            return {
                ok: reply.status < 400, status: reply.status, redirected: false, url,
                json: async () => reply.body,
            };
        },
        FormData: class {},
        URL,
        setTimeout: (fn) => fn(),
        window: { location: { assign: (url) => assigned.push(url) } },
    };
    vm.runInNewContext(script, context);
    await submitHandler({ preventDefault() {} });
    return {
        downloads, fetches, assigned,
        status: elements['humanizer-progress-status'].textContent,
        percent: elements['humanizer-percent'].textContent,
        submit: elements['humanizer-submit'],
    };
}

const queued = { status: 202, body: { state: 'queued', percent: 0, status_url: '/jobs/abc' } };
const running = { status: 200, body: { state: 'running', percent: 50, processed: 3, total: 6, status_url: '/jobs/abc' } };
const done = {
    status: 200,
    body: { state: 'done', percent: 100, rewritten: 46, paragraphs: 101, status_url: '/jobs/abc', download_url: '/jobs/abc/download' },
};

test('a queued job is polled until done, then downloaded once', async () => {
    const result = await runJob(queued, [running, done]);
    assert.deepEqual(result.downloads, ['/jobs/abc/download']);
    assert.equal(result.fetches[0].method, 'POST');
    assert.equal(result.fetches[0].accept, 'application/json');
    assert.deepEqual(result.fetches.slice(1).map((call) => call.url), ['/jobs/abc', '/jobs/abc']);
    assert.equal(result.percent, '100%');
    assert.equal(result.submit.disabled, false);
});

test('the completion message says how much of the document was rewritten', async () => {
    const result = await runJob(queued, [done]);
    assert.match(result.status, /Rewrote 46 of 101 paragraphs/);
    assert.match(result.status, /left as written/);
});

test('the grammar fixer wording comes from the form', async () => {
    const result = await runJob(queued, [done], { dataset: { verb: 'Corrected' } });
    assert.match(result.status, /Corrected 46 of 101 paragraphs/);
});

test('a failed job shows its error and downloads nothing', async () => {
    const failed = { status: 200, body: { state: 'failed', error: 'AI service unavailable', status_url: '/jobs/abc' } };
    const result = await runJob(queued, [failed]);
    assert.deepEqual(result.downloads, []);
    assert.equal(result.status, 'AI service unavailable');
});

test('a rejected submit shows the server message', async () => {
    const busy = { status: 429, body: { error: 'You already have 2 documents processing. Please wait for one to finish.' } };
    const result = await runJob(busy, []);
    assert.deepEqual(result.downloads, []);
    assert.match(result.status, /already have 2 documents/);
    assert.equal(result.fetches.length, 1);
});

test('brief network errors while polling are retried', async () => {
    const result = await runJob(queued, [new Error('offline'), new Error('offline'), done]);
    assert.deepEqual(result.downloads, ['/jobs/abc/download']);
});

test('repeated network errors stop polling with a clear message', async () => {
    const errors = Array.from({ length: 5 }, () => new Error('offline'));
    const result = await runJob(queued, errors);
    assert.deepEqual(result.downloads, []);
    assert.match(result.status, /Lost contact with the server/);
});

test('a started job opens its own progress page when the server gives one', async () => {
    const started = { status: 202, body: { state: 'queued', percent: 0, status_url: '/jobs/abc', view_url: '/jobs/abc/view' } };
    const result = await runJob(started, []);
    assert.deepEqual(result.assigned, ['/jobs/abc/view']);
    assert.deepEqual(result.downloads, []);
    assert.equal(result.fetches.length, 1);  // no polling on this page
});
