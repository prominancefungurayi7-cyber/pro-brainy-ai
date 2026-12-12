import concurrent.futures
import logging
import re
import threading
import time

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from config import Config
from services.redis_client import get_redis

api_key = (Config.GEMINI_API_KEY or '').strip()
MODELS = list(Config.GEMINI_MODELS)
DEFAULT_MODEL = MODELS[0]
FALLBACK_MODELS = MODELS[1:]
TIMEOUT_SECONDS = 45
MAX_PROMPT_CHARS = 50_000

_client = None
if api_key:
    _client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=TIMEOUT_SECONDS * 1000),
    )
elif not Config.TESTING:
    logging.getLogger(__name__).error(
        'GEMINI_API_KEY is missing from this process; all AI tools are unavailable. '
        'Set it on the running service and deploy the change.'
    )


def is_gemini_configured():
    """Report whether this process can make Gemini requests without exposing its key."""
    return _client is not None


class GeminiGenerationError(RuntimeError):
    """A user-safe error for callers that need to reject invalid AI output."""


def _failure(message, raise_on_error):
    if raise_on_error:
        raise GeminiGenerationError(message)
    return message


def _extract_text_from_response(response):
    if response is None:
        return None
    try:
        direct_text = getattr(response, 'text', None)
    except ValueError:
        direct_text = None
    if isinstance(direct_text, str) and direct_text.strip():
        return direct_text
    if hasattr(response, 'candidates') and response.candidates:
        candidate = response.candidates[0]
        content = getattr(candidate, 'content', None)
        if content and hasattr(content, 'parts') and content.parts:
            text_parts = []
            for part in content.parts:
                if getattr(part, 'thought', False):
                    continue
                part_text = getattr(part, 'text', None)
                if isinstance(part_text, str) and part_text.strip():
                    text_parts.append(part_text)
            if text_parts:
                return ''.join(text_parts)
    return None


# When a model reports overload, try the others first for a short while
# instead of paying for a failed round trip on every request. With Redis the
# cooldown is shared by every web and worker process.
OVERLOAD_COOLDOWN_SECONDS = 30
_COOLDOWN_KEY = 'gemini:cooldown:'
_cooldown_until = {}
_cooldown_lock = threading.Lock()


def _mark_overloaded(model_name):
    redis = get_redis()
    if redis is not None:
        try:
            redis.set(_COOLDOWN_KEY + model_name, 1, ex=OVERLOAD_COOLDOWN_SECONDS)
            return
        except Exception:
            logging.getLogger(__name__).warning('Could not share a model cooldown in Redis')
    with _cooldown_lock:
        _cooldown_until[model_name] = time.monotonic() + OVERLOAD_COOLDOWN_SECONDS


def _cooling_models():
    redis = get_redis()
    if redis is not None:
        try:
            flags = redis.mget([_COOLDOWN_KEY + name for name in MODELS])
            return {name for name, flag in zip(MODELS, flags) if flag}
        except Exception:
            logging.getLogger(__name__).warning('Could not read model cooldowns from Redis')
    now = time.monotonic()
    with _cooldown_lock:
        return {name for name, until in _cooldown_until.items() if until > now}


def _models_in_order():
    cooling = _cooling_models()
    return [m for m in MODELS if m not in cooling] + [m for m in MODELS if m in cooling]


def _was_cut_off(response):
    """True when the model stopped at its token limit instead of finishing."""
    candidates = getattr(response, 'candidates', None) or []
    if not candidates:
        return False
    reason = getattr(candidates[0], 'finish_reason', None)
    return getattr(reason, 'name', str(reason or '')).upper().endswith('MAX_TOKENS')


def _parse_retry_seconds(exc_text):
    if not exc_text:
        return None
    match = re.search(r'retry in\s*(\d+(?:\.\d+)?)s', exc_text, re.IGNORECASE)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    match = re.search(r'Retry-After:\s*(\d+)', exc_text, re.IGNORECASE)
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None
    return None


def _is_rate_limit_error(error_text):
    lowered = error_text.lower()
    return (
        'quota' in lowered
        or '429' in error_text
        or 'rate limit' in lowered
        or 'resource_exhausted' in lowered
    )


# Thinking tokens count toward max_output_tokens. Without a cap, a Gemini 3
# model can spend a small budget on reasoning and return truncated JSON such as
# 'Here is the JSON requested:\n```'. Writing and extraction tasks here need
# little reasoning, so keep it low and leave headroom for what remains.
THINKING_HEADROOM_TOKENS = 1024


def _thinking_level(model_name):
    """The configured level, or 'low' where a model does not offer 'minimal'."""
    level = (Config.GEMINI_THINKING_LEVEL or 'low').strip().lower()
    if level == 'minimal' and 'flash-lite' not in model_name:
        return 'low'
    return level


def _model_config(model_name, config):
    if config is not None and not isinstance(config, dict):
        return config
    options = dict(config or {})
    if 'thinking_config' not in options:
        if model_name.startswith('gemini-2.5-flash'):
            options['thinking_config'] = {'thinking_budget': 0}
        elif model_name.startswith('gemini-3'):
            options['thinking_config'] = {'thinking_level': _thinking_level(model_name)}
            if 'max_output_tokens' in options:
                options['max_output_tokens'] += THINKING_HEADROOM_TOKENS
    return options or None


def _contents(prompt, images):
    """The prompt alone, or the prompt followed by labelled image parts."""
    if not images:
        return prompt
    contents = [prompt]
    for label, data, mime_type in images:
        contents.append(label)
        contents.append(types.Part.from_bytes(data=data, mime_type=mime_type))
    return contents


def _generate_with_model(model_name, prompt, config=None, images=None):
    options = {'model': model_name, 'contents': _contents(prompt, images)}
    if config is not None:
        options['config'] = config
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = executor.submit(
            _client.models.generate_content,
            **options,
        )
        try:
            return future.result(timeout=TIMEOUT_SECONDS)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise TimeoutError(
                f'AI generation timed out after {TIMEOUT_SECONDS} seconds. Try again later.'
            ) from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def generate_response(prompt, *, config=None, raise_on_error=False, images=None):
    """Generate text. ``images`` is an optional list of (label, bytes, mime type)."""
    if not _client:
        return _failure('AI service unavailable. Please try again later.', raise_on_error)

    if not prompt or not str(prompt).strip():
        return _failure('Please provide text for the AI to process.', raise_on_error)
    if len(str(prompt)) > MAX_PROMPT_CHARS:
        return _failure('This input is too long to process in one request. Please shorten it.', raise_on_error)

    last_error = None
    saw_rate_limit = False
    retry_seconds = None
    for candidate_model in _models_in_order():
        try:
            response = _generate_with_model(
                candidate_model, prompt, config=_model_config(candidate_model, config),
                images=images,
            )
            if _was_cut_off(response):
                # A truncated answer looks complete to callers; try another model.
                logging.getLogger(__name__).warning('Gemini %s hit its output limit', candidate_model)
                last_error = RuntimeError(f'Model {candidate_model} stopped at its output limit.')
                continue
            text = _extract_text_from_response(response)
            if text:
                return text
            last_error = RuntimeError(f'Model {candidate_model} returned an empty response.')
        except TimeoutError as error:
            return _failure(str(error), raise_on_error)
        except genai_errors.ClientError as error:
            last_error = error
            error_text = str(error)
            if _is_rate_limit_error(error_text):
                saw_rate_limit = True
                retry_seconds = _parse_retry_seconds(error_text) or retry_seconds
                _mark_overloaded(candidate_model)
                continue
        except genai_errors.ServerError as error:
            last_error = error
            error_text = str(error)
            _mark_overloaded(candidate_model)
            if _is_rate_limit_error(error_text):
                saw_rate_limit = True
                retry_seconds = _parse_retry_seconds(error_text) or retry_seconds
            continue
        except Exception as error:
            last_error = error
            error_text = str(error)
            if _is_rate_limit_error(error_text):
                saw_rate_limit = True
                retry_seconds = _parse_retry_seconds(error_text) or retry_seconds
            continue

    if saw_rate_limit:
        logging.getLogger(__name__).warning('Gemini request rate limited across available models')
        if retry_seconds:
            return _failure(
                f'AI is busy. Please retry in about {max(1, round(retry_seconds))} seconds.',
                raise_on_error,
            )
        return _failure('AI is busy. Please try again later.', raise_on_error)
    if last_error:
        # The reason (status and Google's message, never the key) so a failure
        # can be diagnosed from the hosting logs.
        reason = re.sub(r'\s+', ' ', str(last_error))[:300]
        logging.getLogger(__name__).warning('Gemini request failed: %s: %s', type(last_error).__name__, reason)
        return _failure('AI service temporarily unavailable. Please try again.', raise_on_error)
    return _failure('Error generating AI content: unknown error', raise_on_error)
