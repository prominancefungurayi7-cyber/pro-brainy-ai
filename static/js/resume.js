// Resume preview: switch design and colour live; the download uses the same choices.
(function () {
    var paper = document.querySelector('[data-resume-paper]');
    var styleSelect = document.querySelector('[data-resume-style]');
    var accentSelect = document.querySelector('[data-resume-accent]');
    if (!paper || !styleSelect || !accentSelect) return;

    function applyStyle() {
        paper.className = paper.className.replace(/\brp-(classic|modern|minimal|executive)\b/g, '').trim();
        paper.classList.add('rp-' + styleSelect.value);
    }
    function applyAccent() {
        var option = accentSelect.options[accentSelect.selectedIndex];
        if (option && option.dataset.hex) paper.style.setProperty('--rp-accent', option.dataset.hex);
    }
    function syncForm(name, value) {
        var radio = document.querySelector('.resume-form input[name="' + name + '"][value="' + value + '"]');
        if (radio) radio.checked = true;
    }
    styleSelect.addEventListener('change', function () { applyStyle(); syncForm('style', styleSelect.value); });
    accentSelect.addEventListener('change', function () { applyAccent(); syncForm('accent', accentSelect.value); });
})();
