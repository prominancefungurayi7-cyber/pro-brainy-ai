"""One shared Redis connection, or None when REDIS_URL is not configured.

Redis carries the document queue and the state every process must share
(model cooldowns, job progress). Code that uses it falls back to in-process
state when it is absent, which is fine for one process in development.
"""

import logging
import threading

from config import Config

_lock = threading.Lock()
_client = None
_override = None


def get_redis():
    """Return the Redis client, or None when no Redis is configured."""
    global _client
    if _override is not None:
        return _override
    if not Config.REDIS_URL:
        return None
    with _lock:
        if _client is None:
            import redis

            _client = redis.Redis.from_url(
                Config.REDIS_URL, socket_timeout=10, socket_connect_timeout=5,
                health_check_interval=30,
            )
        return _client


def use_redis(client):
    """Tests: route all Redis use to client (for example fakeredis); None to reset."""
    global _override
    _override = client


def redis_ok():
    """True when Redis is configured and answers; None when it is not configured."""
    client = get_redis()
    if client is None:
        return None
    try:
        return bool(client.ping())
    except Exception:
        logging.getLogger(__name__).warning('Redis did not answer a health check')
        return False
