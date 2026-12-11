"""Admin commands: `flask --app app users ...` and `flask --app app credits ...`.

There is deliberately no web page for these. Run them from a shell on the
server (Render: the service's Shell tab) or locally against the database.
"""

import os

import click
from flask.cli import AppGroup
from werkzeug.security import check_password_hash, generate_password_hash

from models.user import User, db
from services import credits as credit_service


def _user(email):
    user = User.query.filter_by(email=email.strip().lower()).first()
    if user is None:
        raise click.ClickException(f'No account uses {email}.')
    return user


def ensure_owner(email, username, password):
    """Create the owner account, or mark an existing one unlimited.

    An existing account is only upgraded if the password matches, so someone
    who registered the owner's email first cannot gain unlimited credits.
    Returns a short description of what happened.
    """
    email = email.strip().lower()
    if len(password) < 12:
        raise click.ClickException('The owner password must be at least 12 characters.')
    user = User.query.filter_by(email=email).first()
    if user is None:
        user = User(username=username.strip() or email.split('@')[0], email=email,
                    password=generate_password_hash(password), unlimited=True)
        db.session.add(user)
        db.session.commit()
        return 'created'
    if not check_password_hash(user.password, password):
        raise click.ClickException(
            'An account with this email exists but the password does not match. '
            'It was not changed. Use `users set-unlimited` after checking who owns it.'
        )
    if not user.unlimited:
        user.unlimited = True
        db.session.commit()
        return 'upgraded'
    return 'unchanged'


def ensure_owner_quietly(logger):
    """Start-up version of ensure-owner: never stops the app from booting."""
    from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

    try:
        result = ensure_owner(os.environ['OWNER_EMAIL'], os.getenv('OWNER_USERNAME', ''),
                              os.environ['OWNER_PASSWORD'])
        if result != 'unchanged':
            logger.info('Owner account %s', result)
    except IntegrityError:
        db.session.rollback()  # another worker created it at the same moment
    except (OperationalError, ProgrammingError):
        db.session.rollback()  # tables not migrated yet; `flask release` handles it
    except click.ClickException as exc:
        db.session.rollback()
        logger.warning('Owner account not set up: %s', exc.message)


def register_commands(app):
    users = AppGroup('users', help='Manage accounts.')
    credits = AppGroup('credits', help='Inspect and adjust credit balances.')

    @app.cli.command('release')
    def release_command():
        """Deploy step: apply database migrations, then ensure the owner account."""
        from flask_migrate import upgrade

        upgrade()
        _ensure_owner_from_env()

    def _ensure_owner_from_env():
        email = os.getenv('OWNER_EMAIL', '').strip()
        password = os.getenv('OWNER_PASSWORD', '')
        if not email or not password:
            click.echo('OWNER_EMAIL/OWNER_PASSWORD not set: skipping owner account.')
            return
        result = ensure_owner(email, os.getenv('OWNER_USERNAME', ''), password)
        click.echo(f'Owner account {result}.')

    @users.command('ensure-owner')
    def ensure_owner_command():
        """Create or upgrade the owner from OWNER_EMAIL, OWNER_USERNAME, OWNER_PASSWORD.

        Does nothing when the variables are not set, so it is safe in a deploy step.
        """
        _ensure_owner_from_env()

    @users.command('create-owner')
    @click.option('--email', prompt=True)
    @click.option('--username', prompt=True)
    @click.password_option()
    def create_owner_command(email, username, password):
        """Create or upgrade an unlimited owner account (prompts for the password)."""
        click.echo(f'Owner account {ensure_owner(email, username, password)}.')

    @users.command('set-unlimited')
    @click.argument('email')
    @click.option('--off', is_flag=True, help='Remove unlimited credits instead.')
    def set_unlimited(email, off):
        """Give an existing account unlimited credits (or remove them with --off)."""
        user = _user(email)
        user.unlimited = not off
        db.session.commit()
        click.echo(f'{user.email}: unlimited={user.unlimited}')

    @credits.command('show')
    @click.argument('email')
    def show(email):
        """Balance and the last 20 changes for an account."""
        user = _user(email)
        balance = 'unlimited' if user.unlimited else f'{user.credits:,}'
        click.echo(f'{user.email}: {balance} credits (ledger total {credit_service.ledger_balance(user.id):,})')
        for entry in credit_service.recent_transactions(user.id):
            click.echo(f'  {entry.created_at:%Y-%m-%d %H:%M} {entry.kind:<12} {entry.delta:+,} '
                       f'-> {entry.balance_after:,} {entry.tool or ""} {entry.note or ""}')

    @credits.command('add')
    @click.argument('email')
    @click.argument('amount', type=int)
    @click.option('--note', default='Manual adjustment')
    def add(email, amount, note):
        """Add (or with a negative AMOUNT, remove) credits, e.g. for a support refund."""
        user = _user(email)
        credit_service.grant(user.id, amount, 'adjust', note=note)
        db.session.refresh(user)
        click.echo(f'{user.email}: {user.credits:,} credits')

    app.cli.add_command(users)
    app.cli.add_command(credits)
