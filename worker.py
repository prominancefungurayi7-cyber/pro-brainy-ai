"""Background worker for Word document jobs (humanizer and grammar fixer).

Run it as its own service next to the web app, with the same environment
variables (REDIS_URL, DATABASE_URL, GEMINI_API_KEY, SECRET_KEY):

    python worker.py
"""

import logging

from services.observability import init_observability

init_observability(service='worker')

from rq import Queue, Worker  # noqa: E402

from config import Config  # noqa: E402
from services.document_jobs import QUEUE_NAME  # noqa: E402
from services.redis_client import get_redis  # noqa: E402


def main():
    redis = get_redis()
    if redis is None:
        raise SystemExit('REDIS_URL is not set: the document worker needs Redis.')
    if not Config.GEMINI_API_KEY:
        logging.getLogger(__name__).error('GEMINI_API_KEY is not set: document jobs will fail.')
    # Load the app once so every job (run in a forked child) starts warm.
    import app  # noqa: F401

    Worker([Queue(QUEUE_NAME, connection=redis)], connection=redis).work()


if __name__ == '__main__':
    main()
