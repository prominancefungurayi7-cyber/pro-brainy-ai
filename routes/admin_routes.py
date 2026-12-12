"""Owner-only diagnostics. Hidden (404) from every other account."""

import re
import time
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, abort, current_app, render_template
from flask_login import current_user, login_required

from services import gemini_service

admin_bp = Blueprint('admin', __name__)

_JSON_CHECK = {
    'response_mime_type': 'application/json',
    'response_json_schema': {
        'type': 'array',
        'items': {'type': 'object', 'properties': {'id': {'type': 'integer'}, 'text': {'type': 'string'}},
                  'required': ['id', 'text']},
    },
    'max_output_tokens': 256,
}


def _owner_only():
    if not current_user.is_authenticated or not current_user.unlimited:
        abort(404)


def _reason(error, key):
    """Google's message without anything that could be the key."""
    text = re.sub(r'\s+', ' ', f'{type(error).__name__}: {error}')
    if key:
        text = text.replace(key, '[key]')
    return re.sub(r'AIza[0-9A-Za-z_\-]{20,}', '[key]', text)[:500]


def _try(model, prompt, config, key=''):
    started = time.monotonic()
    try:
        response = gemini_service._generate_with_model(
            model, prompt, config=gemini_service._model_config(model, config))
        text = gemini_service._extract_text_from_response(response) or ''
        ok = bool(text.strip())
        detail = text.strip()[:120] if ok else 'Empty reply'
    except Exception as error:  # report every failure, never raise
        ok, detail = False, _reason(error, key)
    return {'ok': ok, 'detail': detail, 'seconds': round(time.monotonic() - started, 1)}


@admin_bp.route('/owner/ai-check')
@login_required
def ai_check():
    _owner_only()
    key = current_app.config.get('GEMINI_API_KEY') or ''
    rows = []
    if gemini_service.is_gemini_configured():
        # All checks at once, so the page takes as long as the slowest one.
        with ThreadPoolExecutor(max_workers=2 * len(gemini_service.MODELS)) as pool:
            checks = [(model,
                       pool.submit(_try, model, 'Reply with the single word OK.', None, key),
                       pool.submit(_try, model, 'Return [{"id": 0, "text": "OK"}] as JSON.', _JSON_CHECK, key))
                      for model in gemini_service.MODELS]
            rows = [{'model': model, 'text': text.result(), 'json': json_check.result()}
                    for model, text, json_check in checks]
    return render_template(
        'admin/ai_check.html', rows=rows, configured=gemini_service.is_gemini_configured(),
        key_hint=('…' + key[-4:]) if len(key) > 8 else '', models=gemini_service.MODELS,
        thinking=current_app.config.get('GEMINI_THINKING_LEVEL'),
        cooling=sorted(gemini_service._cooling_models()),
    )
