"""Prepaid word credits: prices, quotes, charges, refunds and grants.

1 credit = 1 word humanized in Standard mode. Every change to a balance locks
the user's row (SELECT ... FOR UPDATE on Postgres) and writes a
CreditTransaction, so the balance can always be rebuilt from the ledger and two
requests can never spend the same credits.

A charge is taken before the AI runs and refunded if the request fails, the
same way the old per-request quota worked. Users see the quote first: the
browser computes it with the same rules (static/js/credits.js) and
/credits/estimate computes it for uploaded files.
"""

import logging
import math
from threading import Lock

from flask import current_app
from sqlalchemy.exc import IntegrityError

from models.credit import CreditTransaction
from models.user import User, db

log = logging.getLogger(__name__)
_balance_lock = Lock()  # SQLite has no row locks; Postgres uses FOR UPDATE.

# Credits per word of input (or per requested word for writers).
WORD_RATES = {
    'humanizer': 1.0,
    'humanizer_deep': 2.0,
    'grammar': 0.5,
    'detector': 0.25,
    'summarizer': 0.5,
    'essay': 1.0,
    'composition': 1.0,
}
# Tools whose size is not measured in words.
FLAT_PRICES = {'resume': 800}
PER_SLIDE = {'ppt': 150, 'ppt_download': 200}

TOOL_LABELS = {
    'humanizer': 'AI Humanizer (Standard)',
    'humanizer_deep': 'AI Humanizer (Deep)',
    'grammar': 'Grammar Fixer',
    'detector': 'AI Detector',
    'summarizer': 'Summarizer',
    'essay': 'Essay Generator',
    'composition': 'Composition Writer',
    'resume': 'Resume Builder',
    'ppt': 'Presentation outline',
    'ppt_download': 'PowerPoint file',
}


class InsufficientCredits(Exception):
    def __init__(self, needed, balance):
        self.needed = needed
        self.balance = balance
        super().__init__(
            f'This needs {needed:,} credits and you have {balance:,}. '
            'Buy more credits or shorten the text.'
        )


def count_words(text):
    """Words as the user sees them: runs of non-space characters.

    static/js/credits.js uses the same rule (text.trim().split(/\\s+/)).
    """
    return len((text or '').split())


def quote_words(tool, words):
    """Credits for a word-priced tool. Rounded up; at least 1 for any input."""
    words = max(0, int(words or 0))
    if words == 0:
        return 0
    return max(1, math.ceil(words * WORD_RATES[tool]))


def quote_slides(tool, slides):
    return PER_SLIDE[tool] * max(0, int(slides))


def quote_flat(tool):
    return FLAT_PRICES[tool]


def humanizer_tool(thorough):
    return 'humanizer_deep' if thorough else 'humanizer'


def price_list():
    """Rows for the pricing page: (label, price text)."""
    rows = []
    for tool, rate in WORD_RATES.items():
        unit = 'requested word' if tool in ('essay', 'composition') else 'word'
        amount = f'{rate:g} credit' + ('' if rate == 1 else 's')
        rows.append((TOOL_LABELS[tool], f'{amount} per {unit}'))
    for tool, price in PER_SLIDE.items():
        rows.append((TOOL_LABELS[tool], f'{price:,} credits per slide'))
    for tool, price in FLAT_PRICES.items():
        rows.append((TOOL_LABELS[tool], f'{price:,} credits'))
    return rows


def _per_word(rate):
    return f'{rate:g} credit{"" if rate == 1 else "s"} per word'


def price_text(tool):
    """Short price line for a tool page, e.g. '1 credit per word (Deep mode: 2 credits per word)'."""
    if tool == 'humanizer':
        return f"{_per_word(WORD_RATES['humanizer'])} (Deep mode: {_per_word(WORD_RATES['humanizer_deep'])})"
    if tool in ('essay', 'composition'):
        return _per_word(WORD_RATES[tool]) + ' requested'
    if tool in WORD_RATES:
        return _per_word(WORD_RATES[tool])
    if tool in PER_SLIDE:
        return f'{PER_SLIDE[tool]:,} credits per slide'
    return f'{FLAT_PRICES[tool]:,} credits per resume'


def short_price(tool):
    """A compact price for small labels, e.g. '0.5 credits/word'."""
    if tool == 'humanizer':
        return f"{WORD_RATES['humanizer']:g}–{WORD_RATES['humanizer_deep']:g} credits/word"
    if tool in WORD_RATES:
        rate = WORD_RATES[tool]
        return f'{rate:g} credit{"" if rate == 1 else "s"}/word'
    if tool in PER_SLIDE:
        return f'{PER_SLIDE[tool]:,} credits/slide'
    return f'{FLAT_PRICES[tool]:,} credits each'


def client_rates():
    """The numbers static/js/credits.js needs to quote in the browser."""
    return {'words': WORD_RATES, 'flat': FLAT_PRICES, 'slides': PER_SLIDE}


def _locked_user(user_id):
    return db.session.query(User).filter(User.id == user_id).with_for_update().populate_existing().first()


def balance_of(user):
    return None if user.unlimited else int(user.credits or 0)


def charge(user_id, tool, credits, words=None, reference=None):
    """Take credits before running a tool. Returns the transaction id.

    Unlimited accounts are recorded with delta 0, so usage reports still see
    them. Raises InsufficientCredits without changing anything.
    """
    credits = int(credits)
    if credits < 0:
        raise ValueError('credits must not be negative')
    with _balance_lock:
        user = _locked_user(user_id)
        if user is None:
            db.session.rollback()
            raise InsufficientCredits(credits, 0)
        if user.unlimited:
            delta = 0
        else:
            if user.credits < credits:
                balance = user.credits
                db.session.rollback()
                raise InsufficientCredits(credits, balance)
            delta = -credits
            user.credits -= credits
        entry = CreditTransaction(
            user_id=user_id, delta=delta, balance_after=user.credits, kind='use',
            tool=tool, words=words, reference=reference,
            note=f'{credits} credits (unlimited account)' if user.unlimited else None,
        )
        db.session.add(entry)
        db.session.commit()
        return entry.id


def refund(charge_id, reason=None):
    """Give back a charge once. Safe to call twice or from two processes."""
    if charge_id is None:
        return False
    with _balance_lock:
        entry = db.session.get(CreditTransaction, charge_id)
        if entry is None or entry.kind != 'use':
            db.session.rollback()
            return False
        user = _locked_user(entry.user_id)
        if user is None:
            db.session.rollback()
            return False
        amount = -entry.delta
        if CreditTransaction.query.filter_by(kind='refund', reference=f'use:{entry.id}').first():
            db.session.rollback()
            return False
        # Never return more than was taken: a partial refund may already exist.
        earlier = CreditTransaction.query.filter_by(kind='refund', reference=f'part:{entry.id}').first()
        if earlier is not None:
            amount = max(0, amount - earlier.delta)
        user.credits += amount
        db.session.add(CreditTransaction(
            user_id=user.id, delta=amount, balance_after=user.credits, kind='refund',
            tool=entry.tool, words=entry.words, reference=f'use:{entry.id}',
            note=(reason or 'Request failed')[:200],
        ))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return False
        return True


def refund_part(charge_id, words_kept, words_billed, reason=None):
    """Return the share of a charge for words a tool left as written.

    Used when some sections could not be rewritten safely and were kept
    exactly as the user wrote them. Happens at most once per charge (the
    ledger's unique kind/reference). Returns the credits given back.
    """
    if charge_id is None or not words_kept or not words_billed:
        return 0
    with _balance_lock:
        entry = db.session.get(CreditTransaction, charge_id)
        if entry is None or entry.kind != 'use' or entry.delta >= 0:
            db.session.rollback()
            return 0
        user = _locked_user(entry.user_id)
        if user is None:
            db.session.rollback()
            return 0
        share = min(1.0, words_kept / words_billed)
        amount = min(-entry.delta, int(-entry.delta * share))
        if amount <= 0 or CreditTransaction.query.filter(
                CreditTransaction.kind == 'refund',
                CreditTransaction.reference.in_((f'use:{entry.id}', f'part:{entry.id}'))).first():
            db.session.rollback()
            return 0
        user.credits += amount
        db.session.add(CreditTransaction(
            user_id=user.id, delta=amount, balance_after=user.credits, kind='refund',
            tool=entry.tool, words=words_kept, reference=f'part:{entry.id}',
            note=(reason or 'Text kept as written')[:200],
        ))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return 0
        return amount


def grant(user_id, credits, kind, reference=None, note=None):
    """Add credits (purchase, signup bonus, manual adjustment).

    With a reference the grant happens at most once per kind. Returns True if
    credits were added. Negative amounts (adjustments) never take a balance
    below zero.
    """
    credits = int(credits)
    with _balance_lock:
        user = _locked_user(user_id)
        if user is None:
            db.session.rollback()
            return False
        if reference and CreditTransaction.query.filter_by(kind=kind, reference=reference).first():
            db.session.rollback()
            return False
        credits = max(credits, -user.credits)
        user.credits += credits
        db.session.add(CreditTransaction(
            user_id=user_id, delta=credits, balance_after=user.credits, kind=kind,
            reference=reference, note=(note or '')[:200] or None,
        ))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return False
        return True


def grant_signup_bonus(user_id):
    amount = current_app.config.get('FREE_SIGNUP_CREDITS', 0)
    if amount > 0:
        grant(user_id, amount, 'signup_bonus', reference=f'user:{user_id}',
              note='Free credits for a new account')


def recent_transactions(user_id, limit=20):
    return (CreditTransaction.query.filter_by(user_id=user_id)
            .order_by(CreditTransaction.id.desc()).limit(limit).all())


def ledger_balance(user_id):
    """The balance rebuilt from the ledger (for audits and tests)."""
    total = db.session.query(db.func.coalesce(db.func.sum(CreditTransaction.delta), 0)).filter(
        CreditTransaction.user_id == user_id).scalar()
    return int(total)


def _aware(moment):
    """SQLite returns naive datetimes; they are stored in UTC."""
    from datetime import timezone

    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def usage_summary(user_id, now=None, scan=500):
    """This month's completed tool runs and the latest activity, for the dashboard.

    Runs whose credits were refunded (the request failed) are not counted.
    Only the latest ``scan`` ledger rows are read, so the page stays fast.
    """
    from collections import Counter
    from datetime import datetime, timezone

    now = now or datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = (CreditTransaction.query.filter_by(user_id=user_id)
            .filter(CreditTransaction.kind.in_(('use', 'refund')))
            .order_by(CreditTransaction.id.desc()).limit(scan).all())
    refunded = {row.reference for row in rows if row.kind == 'refund'}
    partial = {row.reference: row.delta for row in rows
               if row.kind == 'refund' and (row.reference or '').startswith('part:')}
    runs = [row for row in rows if row.kind == 'use' and f'use:{row.id}' not in refunded]
    this_month = [row for row in runs if _aware(row.created_at) >= month_start]
    tools = Counter(TOOL_LABELS.get(row.tool, row.tool or 'Tool').split(' (')[0] for row in this_month)
    return {
        'runs': len(this_month),
        'words': sum(row.words or 0 for row in this_month),
        'credits': -sum(row.delta + partial.get(f'part:{row.id}', 0) for row in this_month),
        'favourite': tools.most_common(1)[0][0] if tools else None,
        'recent': [{
            'tool': TOOL_LABELS.get(row.tool, row.tool or 'Tool'),
            'words': row.words, 'credits': -row.delta, 'when': _aware(row.created_at),
        } for row in runs[:6]],
    }
