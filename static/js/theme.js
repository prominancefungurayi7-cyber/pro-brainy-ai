// Light and dark mode (dark by default). The choice is saved on this device; the page applies it
// before drawing (see the script in base.html) so there is no flash.
(function () {
    var root = document.documentElement;
    var button = document.querySelector('[data-theme-toggle]');
    if (!button) return;
    var label = button.querySelector('[data-theme-label]');
    function show() {
        var dark = root.dataset.theme === 'dark';
        button.setAttribute('aria-pressed', dark ? 'true' : 'false');
        if (label) label.textContent = dark ? 'Light mode' : 'Dark mode';
    }
    button.addEventListener('click', function () {
        var dark = root.dataset.theme !== 'dark';
        if (dark) root.dataset.theme = 'dark'; else delete root.dataset.theme;
        try { localStorage.setItem('pro-brainy-theme', dark ? 'dark' : 'light'); } catch (error) {}
        show();
    });
    show();
})();
