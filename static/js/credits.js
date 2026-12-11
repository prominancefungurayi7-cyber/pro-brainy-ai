(() => {
    // Shows, before a tool runs, how many words it will process and what it
    // will cost. The rules mirror services/credits.py; the server recomputes
    // the price when the form is sent and is always the one that charges.
    const dataTag = document.getElementById('credit-data');
    if (!dataTag) return;
    let data;
    try {
        data = JSON.parse(dataTag.textContent);
    } catch (error) {
        return;
    }
    const rates = data.rates || {};
    const unlimited = data.balance === null || data.balance === undefined;
    const balance = unlimited ? Infinity : Number(data.balance) || 0;
    const fmt = (value) => Number(value).toLocaleString('en-US');
    const clamp = (value, low, high, fallback) => {
        const number = parseInt(value, 10);
        return Number.isFinite(number) ? Math.max(low, Math.min(high, number)) : fallback;
    };

    function countWords(text) {
        const trimmed = (text || '').trim();
        return trimmed ? trimmed.split(/\s+/).length : 0;
    }

    function wordPrice(key, words) {
        if (!(words > 0)) return 0;
        return Math.max(1, Math.ceil(words * rates.words[key]));
    }

    function setup(form) {
        const tool = form.dataset.creditTool;
        const output = form.querySelector('[data-cost-estimate]');
        if (!tool || !output) return;
        const buttons = Array.from(form.querySelectorAll('button[type="submit"]'));
        const textInput = form.querySelector('textarea[name="text"]');
        const fileInput = form.querySelector('input[type="file"][name="file"]');
        const quality = form.querySelector('[name="quality"]');
        let fileEstimate = null; // {words, billed_words} or {error}
        let pending = 0;

        const priceKey = () => (tool === 'humanizer' && quality && quality.value === 'thorough'
            ? 'humanizer_deep' : tool);

        function quote() {
            if (rates.flat && tool in rates.flat) {
                return { credits: rates.flat[tool], detail: 'Fixed price' };
            }
            if (rates.slides && tool in rates.slides) {
                const slides = clamp(form.querySelector('[name="slides"]')?.value, 3, 30, 5);
                return { credits: rates.slides[tool] * slides, detail: `${slides} slides` };
            }
            if (tool === 'essay' || tool === 'composition') {
                const words = clamp(form.querySelector('[name="word_count"]')?.value, 100, 2000, 300);
                return { credits: wordPrice(tool, words), detail: `${fmt(words)} words requested` };
            }
            const file = fileInput && fileInput.files && fileInput.files[0];
            if (file) {
                if (fileEstimate === 'loading') return { loading: true };
                if (!fileEstimate) return null;
                if (fileEstimate.error) return { error: fileEstimate.error };
                const billed = fileEstimate.billed_words;
                let detail = `${fmt(fileEstimate.words)} words in this file`;
                if (billed !== fileEstimate.words) {
                    detail += `; ${fmt(billed)} will be ${tool === 'grammar' ? 'checked' : 'rewritten'} ` +
                        '(headings, short labels and similar lines are kept and not charged)';
                }
                return { credits: wordPrice(priceKey(), billed), detail };
            }
            const words = countWords(textInput && textInput.value);
            if (!words) return null;
            return { credits: wordPrice(priceKey(), words), detail: `${fmt(words)} words` };
        }

        function render() {
            const result = quote();
            output.classList.remove('is-short');
            buttons.forEach((button) => { button.disabled = false; });
            if (!result) {
                output.hidden = true;
                output.textContent = '';
                return;
            }
            output.hidden = false;
            if (result.loading) {
                output.textContent = 'Counting the words in your file…';
                return;
            }
            if (result.error) {
                output.textContent = result.error;
                output.classList.add('is-short');
                return;
            }
            const cost = `${result.detail}. Cost: ${fmt(result.credits)} credits.`;
            if (unlimited) {
                output.textContent = `${cost} Unlimited account: nothing is deducted.`;
                return;
            }
            if (result.credits > balance) {
                output.textContent = `${cost} You have ${fmt(balance)} credits. `;
                const link = document.createElement('a');
                link.href = data.pricing_url;
                link.textContent = 'Buy credits';
                output.appendChild(link);
                output.classList.add('is-short');
                buttons.forEach((button) => { button.disabled = true; });
                return;
            }
            output.textContent = `${cost} You have ${fmt(balance)}; ${fmt(balance - result.credits)} will be left.`;
        }

        async function estimateFile() {
            const file = fileInput.files && fileInput.files[0];
            fileEstimate = null;
            if (!file) {
                render();
                return;
            }
            const request = ++pending;
            fileEstimate = 'loading';
            render();
            const body = new FormData();
            body.append('_csrf_token', form.querySelector('[name="_csrf_token"]')?.value || '');
            body.append('tool', tool);
            if (quality) body.append('quality', quality.value);
            body.append('file', file);
            let result;
            try {
                const response = await fetch(data.estimate_url, {
                    method: 'POST', body, credentials: 'same-origin',
                    headers: { Accept: 'application/json' },
                });
                const json = await response.json().catch(() => ({}));
                result = response.ok ? json
                    : { error: json.error || (response.status === 413
                        ? 'This file is too large to upload.' : 'The file could not be counted.') };
            } catch (error) {
                result = { error: 'The file could not be counted. Check your connection.' };
            }
            if (request === pending) {
                fileEstimate = result;
                render();
            }
        }

        form.addEventListener('input', (event) => {
            if (event.target !== fileInput) render();
        });
        if (quality) quality.addEventListener('change', render);
        if (fileInput) fileInput.addEventListener('change', estimateFile);
        if (fileInput && fileInput.files && fileInput.files[0]) estimateFile();
        else render();
    }

    document.querySelectorAll('form[data-credit-tool]').forEach(setup);
})();
