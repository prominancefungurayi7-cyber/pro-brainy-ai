// Pricing page: show the phone field only for phone-prompt payments, and
// stop double submits while Paynow is contacted.
(function () {
    var form = document.querySelector('[data-checkout]');
    if (!form) return;
    var phoneField = form.querySelector('[data-phone-field]');
    var phone = form.querySelector('#phone');
    var submit = form.querySelector('[data-checkout-submit]');
    function update() {
        var method = form.querySelector('input[name="method"]:checked');
        var needsPhone = !!method && method.value !== 'web';
        if (phoneField) phoneField.hidden = !needsPhone;
        if (phone) phone.required = needsPhone;
        if (submit) submit.textContent = needsPhone ? 'Send payment prompt' : 'Continue to Paynow';
    }
    form.addEventListener('change', update);
    form.addEventListener('submit', function () {
        if (submit) {
            window.setTimeout(function () { submit.disabled = true; submit.textContent = 'Connecting to Paynow...'; }, 0);
        }
    });
    update();
})();
