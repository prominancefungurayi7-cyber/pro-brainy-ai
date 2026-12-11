from flask import Blueprint, g, render_template, request
from routes.credit_routes import PAYMENT_REQUIRED, take_credits
from services.credits import quote_flat
from services.gemini_service import GeminiGenerationError
from services.resume_service import build_resume

resume_bp = Blueprint('resume', __name__)

@resume_bp.route('/resume', methods=['GET', 'POST'])
def resume_generator():
    output = None
    error = None
    status = 200
    if request.method == 'POST':
        name = (request.form.get('name') or '').strip()
        title = (request.form.get('title') or '').strip()
        experience = (request.form.get('experience') or '').strip()
        skills = (request.form.get('skills') or '').strip()
        if len(name) > 150 or len(title) > 150 or len(experience) + len(skills) > 10_000:
            error, status = 'Shorten the resume details: experience and skills together must be 10,000 characters or fewer.', 422
        elif name and title and experience and skills:
            problem = take_credits('resume', quote_flat('resume'))
            if problem:
                return render_template('tools/resume_generator.html', error=problem), PAYMENT_REQUIRED
            try:
                output = build_resume(name, title, experience, skills)
                g.tool_generated = True
            except GeminiGenerationError as exc:
                error, status = str(exc), 503
        else:
            error = 'Please complete every resume field.'

    return render_template('tools/resume_generator.html', output=output, error=error), status
