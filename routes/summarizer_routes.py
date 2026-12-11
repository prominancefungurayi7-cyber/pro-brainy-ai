from flask import Blueprint, g, render_template, request
from services.gemini_service import GeminiGenerationError
from routes.credit_routes import PAYMENT_REQUIRED, take_credits
from services.credits import count_words, quote_words
from services.summarizer_service import summarize_text
from services.upload_text import UploadTextError, check_text_length

summarizer_bp = Blueprint('summarizer', __name__)

@summarizer_bp.route('/summarizer', methods=['GET', 'POST'])
def summarizer():
    output = None
    error = None
    status = 200
    if request.method == 'POST':
        text = (request.form.get('text') or '').strip()
        style = request.form.get('style', 'concise')
        try:
            check_text_length(text)
        except UploadTextError as exc:
            return render_template('tools/summarizer.html', error=str(exc)), 422
        if text:
            words = count_words(text)
            problem = take_credits('summarizer', quote_words('summarizer', words), words)
            if problem:
                return render_template('tools/summarizer.html', error=problem), PAYMENT_REQUIRED
            try:
                output = summarize_text(text, style)
                g.tool_generated = True
            except GeminiGenerationError as exc:
                error, status = str(exc), 503
        else:
            error = 'Please paste text to summarize.'

    return render_template('tools/summarizer.html', output=output, error=error), status
