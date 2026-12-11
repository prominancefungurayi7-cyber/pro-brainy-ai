from datetime import datetime, timezone

from models.user import db


def _now():
    return datetime.now(timezone.utc)


class Payment(db.Model):
    """One Paynow transaction for a credit pack. Credits are added only after Paynow confirms it."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), index=True, nullable=False)
    reference = db.Column(db.String(40), unique=True, nullable=False)
    pack = db.Column(db.String(20), nullable=False)
    credits = db.Column(db.Integer, nullable=False)
    amount_cents = db.Column(db.Integer, nullable=False)
    currency = db.Column(db.String(3), nullable=False, default='USD')
    method = db.Column(db.String(20), nullable=False)
    phone = db.Column(db.String(20))
    # created -> sent -> paid | failed | cancelled
    status = db.Column(db.String(20), nullable=False, default='created', index=True)
    provider_status = db.Column(db.String(40))
    provider_reference = db.Column(db.String(64))
    poll_url = db.Column(db.String(500))
    created_at = db.Column(db.DateTime(timezone=True), default=_now, nullable=False)
    checked_at = db.Column(db.DateTime(timezone=True))
    paid_at = db.Column(db.DateTime(timezone=True))
    granted = db.Column(db.Boolean, nullable=False, default=False)
