// Dashboard: greet by the visitor's own clock and cycle through tips.
(function () {
    var greeting = document.querySelector('[data-greeting]');
    if (greeting) {
        var hour = new Date().getHours();
        greeting.textContent = hour < 5 ? 'Working late' : hour < 12 ? 'Good morning'
            : hour < 17 ? 'Good afternoon' : 'Good evening';
    }
    var tipText = document.querySelector('[data-tip]');
    var nextTip = document.querySelector('[data-next-tip]');
    var source = document.getElementById('dash-tips');
    if (!tipText || !nextTip || !source) return;
    var tips;
    try { tips = JSON.parse(source.textContent); } catch (error) { return; }
    if (!Array.isArray(tips) || tips.length < 2) { nextTip.hidden = true; return; }
    var index = Math.max(0, tips.indexOf(tipText.textContent));
    nextTip.addEventListener('click', function () {
        index = (index + 1) % tips.length;
        tipText.textContent = tips[index];
    });
})();
