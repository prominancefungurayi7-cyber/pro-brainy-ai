import json
import re

from flask import Blueprint, abort, g, render_template, request, send_file

from routes.credit_routes import PAYMENT_REQUIRED, take_credits
from services.credits import quote_flat
from services.gemini_service import GeminiGenerationError
from services.resume_docx import render_resume_docx
from services.resume_service import (
    ACCENTS, STYLES, ResumeInputError, clean_fields, clean_resume, compose_resume,
)

resume_bp = Blueprint('resume', __name__)

DOCX_MIMETYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
MAX_RESUME_JSON = 60_000


def _render(status=200, **context):
    context.setdefault('styles', STYLES)
    context.setdefault('accents', ACCENTS)
    context.setdefault('selected_style', request.form.get('style') or 'modern')
    context.setdefault('selected_accent', request.form.get('accent') or 'teal')
    return render_template('tools/resume_generator.html', **context), status


@resume_bp.route('/resume', methods=['GET', 'POST'])
def resume_generator():
    if request.method != 'POST':
        return _render()
    try:
        fields, style, accent = clean_fields(request.form)
    except ResumeInputError as exc:
        return _render(422, error=str(exc))
    problem = take_credits('resume', quote_flat('resume'))
    if problem:
        return _render(PAYMENT_REQUIRED, error=problem)
    try:
        resume = compose_resume(fields, style)
    except GeminiGenerationError as exc:
        return _render(503, error=str(exc))
    g.tool_generated = True
    return _render(resume=resume, resume_json=json.dumps(resume, ensure_ascii=False),
                   selected_style=style, selected_accent=accent)


@resume_bp.route('/resume/download', methods=['POST'])
def resume_download():
    """Build the Word file for a resume already composed (no AI call, no charge).

    The person may switch design or colour and download again for free.
    """
    raw = request.form.get('resume') or ''
    style = request.form.get('style') or 'modern'
    accent = request.form.get('accent') or 'teal'
    if len(raw) > MAX_RESUME_JSON or style not in STYLES or accent not in ACCENTS:
        abort(400, description='This resume could not be downloaded. Build it again.')
    try:
        resume = clean_resume(json.loads(raw))
    except (TypeError, ValueError):
        abort(400, description='This resume could not be downloaded. Build it again.')
    if not resume['full_name']:
        abort(400, description='This resume could not be downloaded. Build it again.')
    name = re.sub(r'[^A-Za-z0-9]+', '_', resume['full_name']).strip('_') or 'Resume'
    return send_file(render_resume_docx(resume, style, accent), as_attachment=True,
                     download_name=f'{name}_Resume_{style}.docx', mimetype=DOCX_MIMETYPE)
