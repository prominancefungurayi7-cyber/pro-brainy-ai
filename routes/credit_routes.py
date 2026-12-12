"""Credit charging for tool routes, and the pre-run cost estimate for uploads."""

from flask import Blueprint, g, jsonify, request
from flask_login import current_user, login_required

from services import credits as credit_service
from services.auth_security import estimate_allowed
from services.humanizer_service import GRAMMAR, HUMANIZE, DocumentHumanizationError, docx_word_counts
from services.upload_text import UploadTextError, read_uploaded_text

credits_bp = Blueprint('credits', __name__)
PAYMENT_REQUIRED = 402
ESTIMATE_TOOLS = {'humanizer', 'grammar', 'detector', 'summarizer'}


def take_credits(tool, credits, words=None):
    """Charge the signed-in user before the AI runs.

    Returns None on success, or a message for the user when the balance is too
    low. The charge is refunded in app.after_request unless the tool succeeds
    (g.tool_generated) or hands the work to a background job (g.tool_deferred).
    """
    try:
        g.credit_charge_id = credit_service.charge(current_user.id, tool, credits, words)
        g.credit_charged = credits
    except credit_service.InsufficientCredits as exc:
        return str(exc)
    return None


def refund_kept_words(output, billed_words):
    """After a successful run, return credits for sections kept as written. Returns credits."""
    kept = getattr(output, 'unchanged_words', 0)
    charge_id = getattr(g, 'credit_charge_id', None)
    if not kept or charge_id is None:
        return 0
    return credit_service.refund_part(charge_id, kept, billed_words,
                                      'Sections kept as written were not charged')


def refund_shortfall(delivered_words, requested_words):
    """Return credits for requested words a writer could not deliver. Returns credits."""
    charge_id = getattr(g, 'credit_charge_id', None)
    if charge_id is None or delivered_words >= 0.9 * requested_words:
        return 0
    return credit_service.refund_part(charge_id, requested_words - delivered_words, requested_words,
                                      'Shorter than the length requested')


def word_file_cost(content, tool, thorough):
    """(document words, billed words, credits, price key) for a Word upload."""
    mode = GRAMMAR if tool == 'grammar' else HUMANIZE
    total, billed = docx_word_counts(content, mode)
    key = credit_service.humanizer_tool(thorough) if tool == 'humanizer' else tool
    return total, billed, credit_service.quote_words(key, billed), key


def _estimate(tool, thorough, uploaded):
    name = (uploaded.filename or '').lower()
    if name.endswith('.docx') and tool in ('humanizer', 'grammar'):
        total, billed, credits, _ = word_file_cost(uploaded.read(), tool, thorough)
        return total, billed, credits
    text = read_uploaded_text(uploaded, allow_docx=tool == 'detector')
    words = credit_service.count_words(text)
    key = credit_service.humanizer_tool(thorough) if tool == 'humanizer' else tool
    return words, words, credit_service.quote_words(key, words)


@credits_bp.route('/credits/estimate', methods=['POST'])
@login_required
def estimate():
    """Count an uploaded file's words and quote its cost. Nothing is charged."""
    tool = request.form.get('tool', '')
    uploaded = request.files.get('file')
    if tool not in ESTIMATE_TOOLS or uploaded is None or not uploaded.filename:
        return jsonify({'error': 'Choose a file to estimate.'}), 400
    if not estimate_allowed(current_user.id):
        return jsonify({'error': 'Too many estimates. Please wait a minute.'}), 429
    thorough = request.form.get('quality') == 'thorough'
    try:
        words, billed, credits = _estimate(tool, thorough, uploaded)
    except (DocumentHumanizationError, UploadTextError) as exc:
        return jsonify({'error': str(exc)}), 422
    balance = credit_service.balance_of(current_user)
    return jsonify({
        'words': words,
        'billed_words': billed,
        'credits': credits,
        'balance': balance,
        'unlimited': balance is None,
        'enough': balance is None or balance >= credits,
    })
