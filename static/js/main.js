(() => {
    const svg = (paths) =>
        `<svg class="icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
    const ICONS = {
        copy: svg('<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>'),
        check: svg('<path d="M20 6 9 17l-5-5"/>'),
        upload: svg('<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/>'),
        file: svg('<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>'),
    };

    // Busy state for tool forms. Page scripts (Word streaming, PowerPoint)
    // handle their own submits by calling preventDefault; skip those.
    document.querySelectorAll('.tool-container > form').forEach((form) => {
        const submit = form.querySelector('button[type="submit"]');
        if (!submit) return;
        const label = submit.textContent;
        let busy = false;
        form.addEventListener('submit', (event) => {
            if (event.defaultPrevented) return;
            if (busy) {
                event.preventDefault();
                return;
            }
            busy = true;
            // Disable after the browser has collected the form data.
            setTimeout(() => {
                submit.disabled = true;
                submit.textContent = 'Working…';
            }, 0);
        });
        window.addEventListener('pageshow', () => {
            busy = false;
            submit.disabled = false;
            submit.textContent = label;
        });
    });

    // A corrected upload downloads as a file straight away; the page keeps the
    // result and the button for a second copy.
    document.querySelectorAll('form[data-auto-submit]').forEach((form) => form.submit());

    // Copy button on every result.
    document.querySelectorAll('.output-box:not(.no-copy) > h2').forEach((heading) => {
        const body = heading.parentElement.querySelector(':scope > pre, :scope > p');
        if (!body || !navigator.clipboard) return;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-secondary btn-sm';
        button.innerHTML = `${ICONS.copy}<span>Copy</span>`;
        button.addEventListener('click', async () => {
            try {
                await navigator.clipboard.writeText(body.innerText.trim());
                button.innerHTML = `${ICONS.check}<span>Copied</span>`;
            } catch (error) {
                button.innerHTML = `${ICONS.copy}<span>Copy failed</span>`;
            }
            setTimeout(() => { button.innerHTML = `${ICONS.copy}<span>Copy</span>`; }, 1800);
        });
        heading.appendChild(button);
    });

    // Drop zone around file inputs. The real input stays on top (transparent),
    // so clicking, keyboard use and native drag and drop all keep working.
    document.querySelectorAll('.form-group input[type="file"]').forEach((input) => {
        const accept = (input.getAttribute('accept') || '')
            .split(',').map((ext) => ext.trim().replace('.', '').toUpperCase()).filter(Boolean);
        const zone = document.createElement('div');
        zone.className = 'dropzone';
        zone.innerHTML = `<span class="dropzone-icon">${ICONS.upload}</span>
            <span class="dropzone-text"><strong>Choose a file or drag it here</strong>
            <span>${accept.length ? accept.join(', ') : 'Any file'}</span></span>`;
        input.replaceWith(zone);
        zone.appendChild(input);
        const title = zone.querySelector('strong');
        const icon = zone.querySelector('.dropzone-icon');
        const sync = () => {
            const file = input.files && input.files[0];
            zone.classList.toggle('has-file', Boolean(file));
            title.textContent = file ? file.name : 'Choose a file or drag it here';
            icon.innerHTML = file ? ICONS.file : ICONS.upload;
        };
        input.addEventListener('change', sync);
        ['dragenter', 'dragover'].forEach((type) => input.addEventListener(type, () => zone.classList.add('is-dragover')));
        ['dragleave', 'drop'].forEach((type) => input.addEventListener(type, () => zone.classList.remove('is-dragover')));
        window.addEventListener('pageshow', sync);
    });
})();

// After a tool runs, the page comes back with its result (or an error) below
// the form: bring it into view instead of leaving the user at the top.
(() => {
    if (!document.querySelector('.tool-container form[data-credit-tool]')) return;
    const target = document.querySelector(
        '[data-resume-result], .tool-container > .output-box.is-error, ' +
        '.tool-container > .flash.danger, .tool-container > .output-box'
    );
    if (!target) return;
    const smooth = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.requestAnimationFrame(() => target.scrollIntoView({ behavior: smooth ? 'smooth' : 'auto', block: 'start' }));
})();
