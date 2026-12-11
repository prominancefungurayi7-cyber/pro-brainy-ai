from datetime import datetime, timezone

from models.user import db


def _now():
    return datetime.now(timezone.utc)


class CreditTransaction(db.Model):
    """One change to a user's credit balance: the audit trail behind User.credits.

    kind: signup_bonus | purchase | use | refund | adjust.
    reference is unique per kind, so a payment is credited once and a charge
    is refunded once even if two processes try at the same moment.
    """

    __table_args__ = (db.UniqueConstraint('kind', 'reference', name='uq_credit_kind_reference'),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), index=True, nullable=False)
    delta = db.Column(db.Integer, nullable=False)
    balance_after = db.Column(db.Integer, nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    tool = db.Column(db.String(30))
    words = db.Column(db.Integer)
    reference = db.Column(db.String(64))
    note = db.Column(db.String(200))
    created_at = db.Column(db.DateTime(timezone=True), default=_now, nullable=False, index=True)
