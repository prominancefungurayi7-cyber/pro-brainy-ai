const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const script = fs.readFileSync('static/js/credits.js', 'utf8');
// Same numbers as services/credits.py (asserted by tests/test_credits.py).
const RATES = {
    words: { humanizer: 1, humanizer_deep: 2, grammar: 0.5, detector: 0.25, summarizer: 0.5, essay: 1, composition: 1 },
    flat: { resume: 800 },
    slides: { ppt: 150, ppt_download: 200 },
};

function element(extra = {}) {
    const listeners = {};
    return {
        hidden: false, textContent: '', value: '', children: [], disabled: false,
        classList: {
            items: new Set(),
            add(name) { this.items.add(name); },
            remove(name) { this.items.delete(name); },
            contains(name) { return this.items.has(name); },
        },
        appendChild(child) { this.children.push(child); },
        addEventListener(name, handler) { listeners[name] = handler; },
        fire(name, event) { return listeners[name](event || { target: this }); },
        ...extra,
    };
}

function page({ tool, balance = 1000, fields = {}, file = null, estimateReply = null }) {
    const output = element({ hidden: true });
    const button = element();
    const inputs = {
        text: element({ value: fields.text || '' }),
        quality: element({ value: fields.quality || 'balanced' }),
        word_count: element({ value: fields.word_count || '' }),
        slides: element({ value: fields.slides || '' }),
        _csrf_token: element({ value: 'token' }),
        file: element({ files: file ? [file] : [] }),
    };
    const form = element({
        dataset: { creditTool: tool },
        querySelector(selector) {
            if (selector === '[data-cost-estimate]') return output;
            if (selector.startsWith('textarea')) return inputs.text;
            if (selector.includes('type="file"')) return inputs.file;
            const name = /name="([^"]+)"/.exec(selector)?.[1];
            if (name === 'quality') return fields.quality ? inputs.quality : null;
            return inputs[name] || null;
        },
        querySelectorAll: () => [button],
    });
    const fetches = [];
    const context = {
        document: {
            getElementById: () => ({ textContent: JSON.stringify({ rates: RATES, balance, estimate_url: '/credits/estimate', pricing_url: '/pricing' }) }),
            querySelectorAll: () => [form],
            createElement: () => ({ href: '', textContent: '' }),
        },
        fetch: async (url, options) => {
            fetches.push({ url, body: options.body });
            return { ok: true, status: 200, json: async () => estimateReply };
        },
        FormData: class { constructor() { this.entries = []; } append(key, value) { this.entries.push([key, value]); } },
    };
    vm.runInNewContext(script, context);
    return { output, button, inputs, form, fetches };
}

test('pasted text shows words, cost and the balance left', () => {
    const words = Array(736).fill('word').join(' ');
    const { output, button } = page({ tool: 'humanizer', fields: { text: words } });
    assert.equal(output.hidden, false);
    assert.equal(output.textContent, '736 words. Cost: 736 credits. You have 1,000; 264 will be left.');
    assert.equal(button.disabled, false);
});

test('deep mode doubles the cost and blocks when credits are short', () => {
    const words = Array(736).fill('word').join(' ');
    const { output, button } = page({ tool: 'humanizer', fields: { text: words, quality: 'thorough' } });
    assert.match(output.textContent, /Cost: 1,472 credits\. You have 1,000 credits\./);
    assert.equal(output.children[0].href, '/pricing');
    assert.equal(button.disabled, true);
    assert.ok(output.classList.contains('is-short'));
});

test('cost updates as the user types and hides when the box is empty', () => {
    const { output, inputs, form } = page({ tool: 'grammar' });
    assert.equal(output.hidden, true);
    inputs.text.value = 'one two three four five six seven';
    form.fire('input', { target: inputs.text });
    assert.equal(output.textContent, '7 words. Cost: 4 credits. You have 1,000; 996 will be left.');
    inputs.text.value = '   ';
    form.fire('input', { target: inputs.text });
    assert.equal(output.hidden, true);
});

test('unlimited accounts see the cost but nothing is deducted', () => {
    const { output, button } = page({ tool: 'detector', balance: null, fields: { text: 'a b c d e f g h i' } });
    assert.equal(output.textContent, '9 words. Cost: 3 credits. Unlimited account: nothing is deducted.');
    assert.equal(button.disabled, false);
});

test('writers are priced by the requested length, bounded like the server', () => {
    const { output } = page({ tool: 'essay', fields: { word_count: '10000000' } });
    assert.match(output.textContent, /^2,000 words requested\. Cost: 2,000 credits\./);
    const slides = page({ tool: 'ppt_download', fields: { slides: '5' } });
    assert.match(slides.output.textContent, /^5 slides\. Cost: 1,000 credits\./);
    const resume = page({ tool: 'resume', balance: 5000 });
    assert.match(resume.output.textContent, /^Fixed price\. Cost: 800 credits\./);
});

test('uploaded files are counted by the server and only rewritten words are charged', async () => {
    const reply = { words: 3120, billed_words: 2840, credits: 2840, balance: 30000, enough: true };
    const view = page({ tool: 'humanizer', balance: 30000, file: { name: 'report.docx' }, estimateReply: reply });
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(view.fetches.length, 1);
    assert.deepEqual(view.fetches[0].body.entries.map(([key]) => key), ['_csrf_token', 'tool', 'file']);
    assert.match(view.output.textContent, /^3,120 words in this file; 2,840 will be rewritten/);
    assert.match(view.output.textContent, /Cost: 2,840 credits\. You have 30,000; 27,160 will be left\.$/);
});
