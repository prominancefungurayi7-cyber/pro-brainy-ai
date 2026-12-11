"""Make an off-site copy of the production database with pg_dump.

Render's paid Postgres plans keep their own automatic backups. This script is
for a second copy you control (for example, weekly onto your own computer or
cloud storage).

Usage (use the database's *External* connection string from Render):

    python scripts/backup_db.py "postgresql://user:pass@host/db" [backup_folder]

Restore into an empty database with:

    pg_restore --clean --no-owner --dbname "<connection string>" <file.dump>

The dump contains personal data (emails, password hashes, payments): keep it
encrypted and delete old copies you no longer need.
"""

import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    url = argv[1].replace('postgresql+psycopg://', 'postgresql://', 1)
    url = url.replace('postgres://', 'postgresql://', 1)
    folder = Path(argv[2] if len(argv) > 2 else 'backups')
    pg_dump = shutil.which('pg_dump')
    if pg_dump is None:
        print('pg_dump was not found. Install the PostgreSQL client tools first.')
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    target = folder / f'pro-brainy-{stamp}.dump'
    result = subprocess.run(
        [pg_dump, '--format=custom', '--no-owner', '--file', str(target), '--dbname', url],
        check=False,
    )
    if result.returncode != 0:
        target.unlink(missing_ok=True)
        print('Backup failed.')
        return result.returncode
    print(f'Backup written to {target} ({target.stat().st_size:,} bytes).')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
