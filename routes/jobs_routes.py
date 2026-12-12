"""Status, download and progress pages for queued Word document jobs."""

from io import BytesIO

from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from services.document_jobs import JobRejected, get_job, get_result, submit_document_job

jobs_bp = Blueprint('jobs', __name__)
DOCX_MIMETYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
PPTX_MIMETYPE = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'


def _wants_json():
    return 'application/json' in request.headers.get('Accept', '')


def _public(record):
    data = {key: record.get(key) for key in (
        'state', 'percent', 'processed', 'total', 'rewritten', 'paragraphs', 'error', 'filename', 'tool',
        'credits', 'refunded', 'kind', 'message', 'summary', 'returned_credits',
    )}
    data['id'] = record['id']
    data['status_url'] = url_for('jobs.job_status', job_id=record['id'])
    data['view_url'] = url_for('jobs.job_view', job_id=record['id'])
    if record.get('state') == 'done':
        data['download_url'] = url_for('jobs.job_download', job_id=record['id'])
    return data


def queue_word_document(*, tool, uploaded_file, download_name, mode, thorough=False,
                        error_template):
    """Charge for and queue an uploaded .docx for the current user.

    The price covers exactly the paragraphs the job will edit (see
    credit_routes.word_file_cost). JavaScript clients get 202 with the status
    link; plain form posts are sent to a progress page. Credits and the
    request slot are kept unless the job later fails.
    """
    from routes.credit_routes import PAYMENT_REQUIRED, take_credits, word_file_cost
    from services.humanizer_service import DocumentHumanizationError

    def reject(message, status):
        if _wants_json():
            return jsonify({'error': message}), status
        return render_template(error_template, error=message), status

    content = uploaded_file.read()
    if not content.startswith(b'PK'):
        return reject('Please upload a valid .docx file.', 422)
    try:
        _total, billed, credits, price_key = word_file_cost(content, tool, thorough)
    except DocumentHumanizationError as exc:
        return reject(str(exc), 422)
    problem = take_credits(price_key, credits, billed)
    if problem:
        return reject(problem, PAYMENT_REQUIRED)
    try:
        job_id = submit_document_job(
            user_id=current_user.id, tool=tool, content=content,
            download_name=download_name, mode=mode, thorough=thorough,
            reservation_id=getattr(g, 'tool_reservation_id', None),
            credit_charge_id=getattr(g, 'credit_charge_id', None),
        )
    except JobRejected as exc:
        return reject(str(exc), 422 if 'valid .docx' in str(exc) else 429)
    g.tool_deferred = True
    record = get_job(job_id, current_user.id)
    if _wants_json():
        return jsonify(_public(record)), 202
    return redirect(url_for('jobs.job_view', job_id=job_id), code=303)


def _own_job(job_id):
    record = get_job(job_id, current_user.id)
    if record is None:
        abort(404)
    return record


@jobs_bp.route('/jobs/<job_id>')
def job_status(job_id):
    response = jsonify(_public(_own_job(job_id)))
    response.headers['Cache-Control'] = 'no-store'
    return response


@jobs_bp.route('/jobs/<job_id>/view')
def job_view(job_id):
    return render_template('jobs/view.html', job=_public(_own_job(job_id)))


@jobs_bp.route('/jobs/<job_id>/download')
def job_download(job_id):
    record, data = get_result(job_id, current_user.id)
    if record is None or data is None:
        abort(404)
    mimetype = PPTX_MIMETYPE if record['filename'].endswith('.pptx') else DOCX_MIMETYPE
    return send_file(BytesIO(data), as_attachment=True, download_name=record['filename'],
                     mimetype=mimetype)
