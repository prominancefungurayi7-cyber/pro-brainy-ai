from io import BytesIO
from pathlib import Path

from flask import Blueprint, g, render_template, request, send_file
from werkzeug.utils import secure_filename

from routes.credit_routes import PAYMENT_REQUIRED, refund_kept_words, take_credits
from routes.humanizer_routes import rewrite_summary
from services.credits import count_words, quote_words
from routes.jobs_routes import queue_word_document
from services.gemini_service import GeminiGenerationError
from services.grammar_service import DocumentHumanizationError, fix_grammar, text_to_docx
from services.humanizer_service import GRAMMAR
from services.upload_text import UploadTextError, check_text_length, read_uploaded_text


grammar_bp = Blueprint('grammar', __name__)
DOCX_MIMETYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


def _render(status=200, **values):
    return render_template('tools/grammar.html', **values), status


def _corrected_name(filename, extension):
    stem = Path(secure_filename(filename or '') or 'document').stem or 'document'
    return f'{stem}_corrected{extension}'


@grammar_bp.route('/grammar', methods=['GET', 'POST'])
def grammar():
    if request.method == 'GET':
        return _render()

    uploaded_file = request.files.get('file')
    if uploaded_file and uploaded_file.filename:
        if uploaded_file.filename.lower().endswith('.docx'):
            return queue_word_document(
                tool='grammar', uploaded_file=uploaded_file,
                download_name=_corrected_name(uploaded_file.filename, '.docx'),
                mode=GRAMMAR, error_template='tools/grammar.html',
            )
        try:
            user_text = read_uploaded_text(uploaded_file)
        except UploadTextError as exc:
            return _render(422, error=str(exc))
        is_pdf = uploaded_file.filename.lower().endswith('.pdf')
        download_name = _corrected_name(uploaded_file.filename, '.docx' if is_pdf else '.txt')
    else:
        user_text = (request.form.get('text') or '').strip()
        try:
            check_text_length(user_text)
        except UploadTextError as exc:
            return _render(422, error=str(exc))
        download_name = None
    if not (user_text or '').strip():
        return _render(error='Please paste text to fix.')

    words = count_words(user_text)
    problem = take_credits('grammar', quote_words('grammar', words), words)
    if problem:
        return _render(PAYMENT_REQUIRED, error=problem)
    try:
        output = fix_grammar(user_text.strip())
    except (DocumentHumanizationError, GeminiGenerationError) as exc:
        return _render(503 if isinstance(exc, GeminiGenerationError) else 422, error=str(exc))
    g.tool_generated = True
    returned = refund_kept_words(output, words)
    return _render(output=output, notice=rewrite_summary(output, 'Corrected', returned),
                   download_name=download_name or 'corrected.txt',
                   auto_download=download_name is not None)


@grammar_bp.route('/grammar/download', methods=['POST'])
def grammar_download():
    content = request.form.get('download_content') or ''
    if not content.strip():
        return _render(422, error='Nothing to download.')
    filename = secure_filename(request.form.get('download_filename') or '')
    if filename.lower().endswith('.docx'):
        return send_file(text_to_docx(content), as_attachment=True,
                         download_name=filename, mimetype=DOCX_MIMETYPE)
    if not filename.lower().endswith('.txt'):
        filename = 'corrected.txt'
    return send_file(BytesIO(content.encode('utf-8')), as_attachment=True,
                     download_name=filename, mimetype='text/plain')
