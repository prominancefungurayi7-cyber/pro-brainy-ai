// Pricing page: label the phone field for the chosen wallet, and
// stop double submits while Paynow is contacted.
(function () {
    var form = document.querySelector('[data-checkout]');
    if (!form) return;
    var phoneField = form.querySelector('[data-phone-field]');
    var phone = form.querySelector('#phone');
    var submit = form.querySelector('[data-checkout-submit]');
    var phoneLabel = form.querySelector('[data-phone-label]');
    var phoneHint = form.querySelector('[data-phone-hint]');
    var METHODS = {
        ecocash: { label: 'EcoCash number', hint: 'You will get a prompt on this phone. Enter your PIN there to pay.', button: 'Pay with EcoCash' },
        innbucks: { label: 'InnBucks number', hint: 'Your InnBucks account number. You will get a code to approve in the InnBucks app.', button: 'Get InnBucks code' },
    };
    function update() {
        var method = form.querySelector('input[name="method"]:checked');
        var info = method && METHODS[method.value];
        if (phoneField) phoneField.hidden = !info;
        if (phone) phone.required = !!info;
        if (info && phoneLabel) phoneLabel.textContent = info.label;
        if (info && phoneHint) phoneHint.textContent = info.hint;
        if (submit) submit.textContent = info ? info.button : 'Continue to Paynow';
    }
    // Custom amount: pick the custom card when typing, and show the credits it buys.
    var amount = form.querySelector('[data-custom-amount]');
    var customRadio = form.querySelector('input[name="pack"][value="custom"]');
    var customCredits = form.querySelector('[data-custom-credits]');
    function updateCustom() {
        if (!amount || !customCredits) return;
        var custom = !!customRadio && customRadio.checked;
        amount.required = custom;
        var text = amount.value.trim().replace(/^\$/, '');
        var value = Number(text);
        var min = Number(amount.dataset.min), max = Number(amount.dataset.max);
        if (!text || !/^\d{1,6}(\.\d{1,2})?$/.test(text)) {
            customCredits.textContent = text ? 'Enter dollars, such as 1 or 2.50' : 'Pay what you need';
        } else if (value < min || value > max) {
            customCredits.textContent = '$' + min.toFixed(2) + ' to $' + max.toFixed(2);
        } else {
            var credits = Math.floor(Math.round(value * 100) * Number(amount.dataset.perUsd) / 100);
            customCredits.textContent = credits.toLocaleString() + ' credits';
        }
    }
    if (amount) {
        amount.addEventListener('focus', function () {
            if (customRadio && !customRadio.checked) { customRadio.checked = true; update(); updateBar(); }
        });
        amount.addEventListener('input', updateCustom);
    }
    // The bar beside the button always says what is being bought and for how much.
    var choice = form.querySelector('[data-checkout-choice]');
    var price = form.querySelector('[data-checkout-price]');
    function updateBar() {
        if (!choice || !price) return;
        var pack = form.querySelector('input[name="pack"]:checked');
        if (!pack) return;
        if (pack.value !== 'custom') {
            choice.textContent = pack.dataset.packLabel || '';
            price.textContent = '$' + (pack.dataset.packPrice || '');
            return;
        }
        var text = amount ? amount.value.trim().replace(/^\$/, '') : '';
        var value = Number(text);
        var ok = /^\d{1,6}(\.\d{1,2})?$/.test(text) && value >= Number(amount.dataset.min) && value <= Number(amount.dataset.max);
        choice.textContent = ok ? 'Custom · ' + customCredits.textContent : 'Custom amount: enter dollars';
        price.textContent = ok ? '$' + value.toFixed(2) : '';
    }
    if (amount) amount.addEventListener('input', updateBar);
    form.addEventListener('change', function () { update(); updateCustom(); updateBar(); });
    form.addEventListener('submit', function () {
        if (submit) {
            window.setTimeout(function () { submit.disabled = true; submit.textContent = 'Starting payment...'; }, 0);
        }
    });
    update();
    updateCustom();
    updateBar();
})();
