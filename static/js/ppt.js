(() => {
    // Presentations are built in the background: submit, poll the job, then
    // download the finished .pptx.
    const form = document.getElementById('ppt-download-form');
    const panel = document.getElementById('ppt-progress');
    const bar = document.getElementById('ppt-progress-bar');
    const percent = document.getElementById('ppt-percent');
    const status = document.getElementById('ppt-download-status');
    const errorBox = document.getElementById('ppt-download-error');
    if (!form || !panel || !status || !errorBox) return;
    const button = form.querySelector('button[type="submit"]');
    const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    const MAX_POLL_FAILURES = 5;
    let busy = false;

    function show(value, message) {
        const safe = Math.max(0, Math.min(100, Number(value) || 0));
        if (bar) bar.value = safe;
        if (percent) percent.textContent = `${safe}%`;
        status.textContent = message;
    }

    async function readJson(response) {
        try {
            return await response.json();
        } catch (error) {
            return {};
        }
    }

    async function poll(job) {
        let failures = 0;
        let delay = 1500;
        while (job.state === 'queued' || job.state === 'running') {
            show(job.percent, job.state === 'queued'
                ? 'Waiting for a free slot. Your presentation is next in line.'
                : (job.message || 'Working on your slides.'));
            await wait(delay);
            delay = Math.min(delay + 500, 3000);
            try {
                const response = await fetch(job.status_url, {
                    headers: { Accept: 'application/json' }, credentials: 'same-origin', cache: 'no-store',
                });
                if (!response.ok) throw new Error(`status ${response.status}`);
                job = await readJson(response);
                failures = 0;
            } catch (error) {
                failures += 1;
                if (failures >= MAX_POLL_FAILURES) {
                    throw new Error('Lost contact with the server. Your presentation may still finish: refresh to check.');
                }
            }
        }
        return job;
    }

    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (busy || !form.reportValidity()) return;
        busy = true;
        button.disabled = true;
        panel.hidden = false;
        errorBox.hidden = true;
        show(0, 'Sending your request.');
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
            const started = await readJson(response);
            if (!response.ok || !started.status_url) {
                throw new Error(started.error || 'The presentation could not be started. Please try again.');
            }
            // Go to the job's own page: it shows progress, then the result and
            // the download, and survives a refresh.
            if (started.view_url) {
                window.location.assign(started.view_url);
                return;
            }
            const job = await poll(started);
            if (job.state !== 'done' || !job.download_url) {
                throw new Error(job.error || 'The presentation could not be completed. Please try again.');
            }
            const link = document.createElement('a');
            link.href = job.download_url;
            link.rel = 'noopener';
            document.body.appendChild(link);
            link.click();
            link.remove();
            show(100, `${job.summary || 'Your presentation is ready.'} The download is starting.`);
        } catch (error) {
            errorBox.textContent = error.message || 'The presentation could not be completed.';
            errorBox.hidden = false;
            panel.hidden = true;
        } finally {
            busy = false;
            button.disabled = false;
        }
    });
})();
