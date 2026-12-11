import json

from flask import Blueprint, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from werkzeug.utils import secure_filename

from routes.credit_routes import PAYMENT_REQUIRED, take_credits
from services.credits import quote_slides
from services.document_jobs import JobRejected, get_job, submit_document_job
from services.gemini_service import GeminiGenerationError
from services.ppt_service import MAX_PPT_SLIDES, generate_presentation, plain, validate_request

ppt_bp = Blueprint('ppt', __name__)


def _wants_json():
    return 'application/json' in request.headers.get('Accept', '')


def _reject(message, status):
    if _wants_json():
        return jsonify({'error': message}), status
    return render_template('tools/ppt_generator.html', error=message,
                           max_slides=MAX_PPT_SLIDES), status


@ppt_bp.route('/ppt/download', methods=['POST'])
def ppt_download():
    """Charge for and queue a PowerPoint deck; it is built in the background."""
    from routes.jobs_routes import _public

    topic = plain(request.form.get('topic')).strip()
    audience = plain(request.form.get('audience')).strip()
    detail_level = (request.form.get('detail_level') or 'medium').strip()
    include_images = request.form.get('include_diagrams') == 'on'
    try:
        slide_count = int(request.form.get('slides') or 5)
        validate_request(topic, audience, slide_count, detail_level)
    except ValueError as exc:
        message = str(exc)
        if 'invalid literal' in message:
            message = f'Choose 3 to {MAX_PPT_SLIDES} slides.'
        return _reject(message, 422)
    problem = take_credits('ppt_download', quote_slides('ppt_download', slide_count))
    if problem:
        return _reject(problem, PAYMENT_REQUIRED)
    params = {'topic': topic, 'audience': audience, 'slides': slide_count,
              'detail_level': detail_level, 'include_images': include_images}
    name = secure_filename(topic).strip('_-')[:70] or 'presentation'
    try:
        job_id = submit_document_job(
            user_id=current_user.id, tool='ppt', kind='ppt',
            content=json.dumps(params).encode('utf-8'), download_name=f'{name}.pptx',
            reservation_id=getattr(g, 'tool_reservation_id', None),
            credit_charge_id=getattr(g, 'credit_charge_id', None),
        )
    except JobRejected as exc:
        return _reject(str(exc), 429)
    g.tool_deferred = True
    if _wants_json():
        return jsonify(_public(get_job(job_id, current_user.id))), 202
    return redirect(url_for('jobs.job_view', job_id=job_id), code=303)


@ppt_bp.route('/ppt', methods=['GET', 'POST'])
def ppt_generator():
    output = None
    error = None
    status = 200
    if request.method == 'POST':
        topic = (request.form.get('topic') or '').strip()
        audience = request.form.get('audience')
        slides = request.form.get('slides', 5)
        try:
            slides = max(3, min(MAX_PPT_SLIDES, int(slides)))
        except (ValueError, TypeError):
            slides = 5

        if len(topic) > 500 or len(audience or '') > 200:
            error, status = 'Keep the topic to 500 characters and the audience to 200 or fewer.', 422
        elif topic:
            problem = take_credits('ppt', quote_slides('ppt', slides))
            if problem:
                return render_template('tools/ppt_generator.html', error=problem,
                                       max_slides=MAX_PPT_SLIDES), PAYMENT_REQUIRED
            try:
                output = generate_presentation(topic, audience, slides)
                g.tool_generated = True
            except GeminiGenerationError as exc:
                error, status = str(exc), 503
        else:
            error = 'Please enter a presentation topic.'

    return render_template('tools/ppt_generator.html', output=output, error=error,
                           max_slides=MAX_PPT_SLIDES), status
