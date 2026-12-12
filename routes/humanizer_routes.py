from io import BytesIO

from flask import Blueprint, g, render_template, request, send_file
from werkzeug.utils import secure_filename

from routes.credit_routes import PAYMENT_REQUIRED, refund_kept_words, take_credits
from routes.jobs_routes import queue_word_document
from services.credits import count_words, humanizer_tool, quote_words
from services.humanizer_service import HUMANIZE, DocumentHumanizationError, humanize_text
from services.upload_text import UploadTextError, check_text_length, read_uploaded_text


humanizer_bp = Blueprint('humanizer', __name__)


def rewrite_summary(output, verb, returned_credits=0):
    """One line saying how much of the text changed, e.g. 'Rewrote 4 of 6 paragraphs.'"""
    parts = []
    changed = getattr(output, 'changed_paragraphs', None)
    total = getattr(output, 'total_paragraphs', None)
    if changed is not None and total and total > 1:
        parts.append(f'{verb} {changed} of {total} paragraphs.')
    unchanged = getattr(output, 'unchanged_sections', 0)
    if unchanged:
        parts.append(f'{unchanged} of {output.total_sections} sections could not be changed '
                     'without altering facts or wording, so they were kept exactly as you wrote them.')
        if returned_credits:
            parts.append(f'{returned_credits:,} credits for those sections were returned.')
    return ' '.join(parts) or None


@humanizer_bp.route('/humanizer', methods=['GET', 'POST'])
def humanizer():
    output = None
    orig_filename = None
    error = None
    notice = None

    if request.method == 'POST':
        thorough = request.form.get('quality') == 'thorough'
        uploaded_file = request.files.get('file')
        if uploaded_file and uploaded_file.filename.lower().endswith('.docx'):
            safe_name = secure_filename(uploaded_file.filename) or 'document.docx'
            return queue_word_document(
                tool='humanizer', uploaded_file=uploaded_file,
                download_name=f'{safe_name[:-5] or "document"}_humanized.docx',
                mode=HUMANIZE, thorough=thorough, error_template='tools/humanizer.html',
            )
        try:
            user_text = (
                read_uploaded_text(uploaded_file)
                if uploaded_file else check_text_length(request.form.get('text'))
            )
        except UploadTextError as exc:
            user_text = None
            error = str(exc)
        # preserve original filename when available (from upload or redirected form)
        orig_filename = (uploaded_file.filename if uploaded_file and uploaded_file.filename else None)

        if error is None and user_text and user_text.strip():
            words = count_words(user_text)
            problem = take_credits(humanizer_tool(thorough), quote_words(humanizer_tool(thorough), words), words)
            if problem:
                return render_template('tools/humanizer.html', error=problem), PAYMENT_REQUIRED
            try:
                output = humanize_text(user_text.strip(), thorough)
                g.tool_generated = True
                notice = rewrite_summary(output, 'Rewrote', refund_kept_words(output, words))
            except DocumentHumanizationError as exc:
                error = str(exc)
        elif error is None:
            error = 'Please paste text or upload a .txt, .pdf, or .docx file to humanize.'

    return render_template('tools/humanizer.html', output=output, error=error,
                           orig_filename=orig_filename,
                           notice=notice), (422 if error else 200)


@humanizer_bp.route('/humanizer/download', methods=['POST'])
def humanizer_download():
    # Pasted text and text extracted from PDFs are plain text downloads.
    content = request.form.get('download_content')

    if not content:
        return render_template('tools/humanizer.html', output='Nothing to download.' )

    filename = secure_filename(request.form.get('download_filename') or '')
    if not filename.lower().endswith('.txt'):
        filename = 'humanized.txt'
    bio = BytesIO()
    bio.write((content or '').encode('utf-8'))
    bio.seek(0)
    return send_file(bio, as_attachment=True, download_name=filename, mimetype='text/plain')
