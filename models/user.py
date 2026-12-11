from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from datetime import datetime, timezone


db = SQLAlchemy()


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    # Prepaid credit balance (1 credit = 1 word humanized in Standard mode).
    # Change it only through services.credits, which locks the row and writes
    # a matching CreditTransaction.
    credits = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    # Owner/staff accounts: tools never charge credits. Set with
    # `flask --app app users set-unlimited`; there is no web route for it.
    unlimited = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())


class SignupSignal(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), unique=True, nullable=False)
    device_hash = db.Column(db.String(64), index=True, nullable=False)
    name_key = db.Column(db.String(64), index=True, nullable=False)
    duplicate_name_seen = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class AuthAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    scope = db.Column(db.String(20), index=True, nullable=False)
    key_hash = db.Column(db.String(64), index=True, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
