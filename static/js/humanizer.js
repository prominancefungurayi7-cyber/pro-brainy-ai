(() => {
    // Word documents are processed in the background: submit, poll the job's
    // status, then download the finished file. Other uploads use the normal form.
    const form = document.getElementById('humanizer-form');
    const fileInput = document.getElementById('file');
    const panel = document.getElementById('humanizer-progress');
    const progress = document.getElementById('humanizer-progress-bar');
    const percent = document.getElementById('humanizer-percent');
    const status = document.getElementById('humanizer-progress-status');
    const submit = document.getElementById('humanizer-submit');
    if (!form || !fileInput || !panel || !progress || !percent || !status || !submit) return;
    // The Grammar Fixer reuses this client; its wording comes from data attributes.
    const copy = form.dataset || {};
    const busyLabel = copy.busyLabel || 'Humanizing document…';
    const verb = copy.verb || 'Rewrote';
    const keptNote = copy.keptNote ||
        'Headings, short labels, table cells and paragraphs with images or links were left as written.';
    const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    const MAX_POLL_FAILURES = 5;

    function showProgress(value, message) {
        const safeValue = Math.max(0, Math.min(100, Number(value) || 0));
        progress.value = safeValue;
        percent.textContent = `${safeValue}%`;
        status.textContent = message;
    }

    function describe(job) {
        if (job.state === 'queued') return 'Waiting for a free slot. Your document is next in line.';
        if (job.total) return `Working through ${job.processed || 0} of ${job.total} paragraphs.`;
        return 'Reading your Word document.';
    }

    function summary(job) {
        const rewritten = Number(job.rewritten);
        const paragraphs = Number(job.paragraphs);
        if (job.rewritten === null || job.rewritten === undefined || !Number.isFinite(rewritten) || !(paragraphs > 0)) {
            return 'Complete. Your Word file is downloading.';
        }
        const returned = Number(job.returned_credits) > 0
            ? ` ${Number(job.returned_credits).toLocaleString()} credits for paragraphs kept as written were returned.` : '';
        return `Complete. ${verb} ${rewritten} of ${paragraphs} paragraphs. Your Word file is downloading.` +
            (rewritten < paragraphs ? ` ${keptNote}` : '') + returned;
    }

    async function readJson(response) {
        try {
            return await response.json();
        } catch (error) {
            return {};
        }
    }

    function download(url) {
        const link = document.createElement('a');
        link.href = url;
        link.rel = 'noopener';
        document.body.appendChild(link);
        link.click();
        link.remove();
    }

    async function poll(job) {
        let failures = 0;
        let delay = 1200;
        while (job.state === 'queued' || job.state === 'running') {
            showProgress(job.percent, describe(job));
            await wait(delay);
            delay = Math.min(delay + 400, 3000);
            try {
                const response = await fetch(job.status_url, {
                    headers: { Accept: 'application/json' },
                    credentials: 'same-origin',
                    cache: 'no-store',
                });
                if (response.redirected && new URL(response.url).pathname === '/login') {
                    window.location.assign(response.url);
                    return null;
                }
                if (!response.ok) throw new Error(`status ${response.status}`);
                job = await readJson(response);
                failures = 0;
            } catch (error) {
                failures += 1;
                if (failures >= MAX_POLL_FAILURES) {
                    throw new Error('Lost contact with the server. Your document may still finish: refresh this page to check.');
                }
            }
        }
        return job;
    }

    form.addEventListener('submit', async (event) => {
        const file = fileInput.files?.[0];
        if (!file || !file.name.toLowerCase().endsWith('.docx')) return;
        event.preventDefault();
        panel.hidden = false;
        panel.classList.remove('is-error');
        showProgress(0, 'Uploading your Word document.');
        submit.disabled = true;
        const originalLabel = submit.textContent;
        submit.textContent = busyLabel;
        try {
            const response = await fetch(form.action, {
                method: 'POST',
                body: new FormData(form),
                headers: { Accept: 'application/json' },
                credentials: 'same-origin',
                cache: 'no-store',
            });
            if (response.redirected && new URL(response.url).pathname === '/login') {
                window.location.assign(response.url);
                return;
            }
            if (response.status === 413) throw new Error('This Word file is too large to upload.');
            const started = await readJson(response);
            if (!response.ok || !started.status_url) {
                throw new Error(started.error || 'The document request failed. Please try again.');
            }
            // Go to the job's own page: it shows progress, then the result and
            // the download, and survives a refresh.
            if (started.view_url) {
                window.location.assign(started.view_url);
                return;
            }
            const job = await poll(started);
            if (!job) return;
            if (job.state !== 'done' || !job.download_url) {
                throw new Error(job.error || 'The document could not be completed. Please try again.');
            }
            download(job.download_url);
            showProgress(100, summary(job));
        } catch (error) {
            panel.classList.add('is-error');
            status.textContent = error.message || 'The document could not be completed. Please try again.';
        } finally {
            submit.disabled = false;
            submit.textContent = originalLabel;
        }
    });
})();
