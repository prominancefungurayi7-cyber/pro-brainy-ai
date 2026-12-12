"""Pricing, Paynow checkout and payment status pages."""

import logging

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from models.payment import Payment
from services import credits as credit_service
from services.billing_service import (
    BillingError, billing_enabled, credit_packs, custom_amount_settings, missing_billing_settings,
    refresh_payment,
    start_payment,
)

billing_bp = Blueprint('billing', __name__)
log = logging.getLogger(__name__)


def _own_payment(reference):
    payment = Payment.query.filter_by(reference=reference, user_id=current_user.id).first()
    if payment is None:
        abort(404)
    return payment


def _payment_state(payment):
    return {
        'reference': payment.reference,
        'status': payment.status,
        'paid': payment.status == 'paid',
        'done': payment.status in ('paid', 'failed', 'cancelled'),
    }


_ACTIVITY = {'signup_bonus': 'Free credits', 'purchase': 'Credits bought',
             'refund': 'Returned', 'adjust': 'Adjustment'}


def activity_label(entry):
    if entry.kind == 'use':
        label = credit_service.TOOL_LABELS.get(entry.tool, 'Tool')
        return f'{label}, {entry.words:,} words' if entry.words else label
    label = _ACTIVITY.get(entry.kind, entry.kind)
    if entry.kind == 'refund' and entry.tool:
        label += ' (' + credit_service.TOOL_LABELS.get(entry.tool, 'tool') + ')'
    return label


@billing_bp.route('/pricing')
@login_required
def pricing():
    return render_template(
        'billing/pricing.html', packs=credit_packs(), custom=custom_amount_settings(),
        enabled=billing_enabled(),
        balance=credit_service.balance_of(current_user), price_list=credit_service.price_list(),
        transactions=credit_service.recent_transactions(current_user.id),
        activity_label=activity_label,
        missing_settings=missing_billing_settings() if current_user.unlimited else [],
    )


@billing_bp.route('/billing/checkout', methods=['POST'])
@login_required
def checkout():
    method = request.form.get('method', '')
    try:
        payment, browser_url, details = start_payment(
            current_user, request.form.get('pack', ''), method, request.form.get('phone'),
            amount=request.form.get('amount'),
        )
    except BillingError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('billing.pricing'))
    if browser_url and method == 'web':
        return redirect(browser_url)
    if method == 'innbucks':
        # Shown on the payment page; kept in the session, not the database.
        session['innbucks'] = {'reference': payment.reference, 'code': details['code'],
                               'expires': details['expires']}
    return redirect(url_for('billing.payment_page', reference=payment.reference))


@billing_bp.route('/billing/payments/<reference>')
@login_required
def payment_page(reference):
    payment = _own_payment(reference)
    payment = refresh_payment(payment.reference) or payment
    innbucks = session.get('innbucks') or {}
    if innbucks.get('reference') != payment.reference:
        innbucks = {}
    return render_template('billing/payment.html', payment=payment, innbucks=innbucks)


@billing_bp.route('/billing/payments/<reference>/status')
@login_required
def payment_status(reference):
    payment = _own_payment(reference)
    payment = refresh_payment(payment.reference) or payment
    return jsonify(_payment_state(payment))


@billing_bp.route('/billing/return/<reference>')
@login_required
def payment_return(reference):
    payment = _own_payment(reference)
    refresh_payment(payment.reference, force=True)
    return redirect(url_for('billing.payment_page', reference=payment.reference))


@billing_bp.route('/billing/paynow/result', methods=['POST'])
def paynow_result():
    # Paynow's server-to-server notice. Its contents are not trusted: the
    # payment is looked up by reference and re-checked with a signed poll.
    reference = (request.form.get('reference') or '').strip()
    if reference and len(reference) <= 40:
        try:
            refresh_payment(reference, force=True)
        except Exception:
            log.exception('Could not process a Paynow result notice')
    return 'OK', 200
