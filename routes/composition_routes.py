from flask import Blueprint, g, render_template, request
from routes.credit_routes import PAYMENT_REQUIRED, refund_shortfall, take_credits
from services.credits import quote_words
from services.gemini_service import GeminiGenerationError
from services.composition_service import generate_composition

composition_bp = Blueprint('composition', __name__)


@composition_bp.route('/composition', methods=['GET', 'POST'])
def composition_writer():
    output = None
    error = None
    notice = None
    status = 200
    if request.method == 'POST':
        topic = (request.form.get('topic') or '').strip()
        word_count = request.form.get('word_count', 300)
        education_level = request.form.get('education_level', 'Primary school')

        try:
            word_count = max(100, min(2000, int(word_count)))
        except (ValueError, TypeError):
            word_count = 300

        if len(topic) > 500:
            error, status = 'Keep the composition topic to 500 characters or fewer.', 422
        elif topic:
            problem = take_credits('composition', quote_words('composition', word_count), word_count)
            if problem:
                return render_template('tools/composition_writer.html', error=problem), PAYMENT_REQUIRED
            try:
                output = generate_composition(topic, word_count, education_level)
                g.tool_generated = True
                delivered = len(output.split())
                returned = refund_shortfall(delivered, word_count)
                if returned:
                    notice = (f'The composition came out at {delivered:,} words, shorter than the '
                              f'{word_count:,} you asked for, so {returned:,} credits were returned.')
            except GeminiGenerationError as exc:
                error, status = str(exc), 503
        else:
            error = 'Please enter a composition topic.'

    return render_template('tools/composition_writer.html', output=output, error=error, notice=notice,
                           output_words=len(output.split()) if output else None), status
