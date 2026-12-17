from datetime import datetime, timezone

from flask import Blueprint, render_template
from flask_login import current_user, login_required

from services.credits import short_price, usage_summary

dashboard_bp = Blueprint('dashboard', __name__)

# (endpoint, name, icon, price key, one-line description)
REWRITE_TOOLS = [
    ('detector.detector', 'Writing Style Review', 'scan', 'detector',
     'See which patterns make writing sound machine-made, and what to change.'),
    ('humanizer.humanizer', 'AI Humanizer', 'sparkles', 'humanizer',
     'Make stiff or AI-sounding text read naturally. Facts and citations stay.'),
    ('grammar.grammar', 'Grammar Fixer', 'spellcheck', 'grammar',
     'Fix spelling, grammar and unclear sentences, even in Word files.'),
    ('summarizer.summarizer', 'Summarizer', 'summary', 'summarizer',
     'Turn long articles and notes into a clear summary.'),
]
CREATE_TOOLS = [
    ('essay.essay_generator', 'Essay Generator', 'file-text', 'essay',
     'A structured essay at your length and education level.'),
    ('composition.composition_writer', 'Composition Writer', 'pen', 'composition',
     'Stories and compositions, from primary school upwards.'),
    ('resume.resume_generator', 'Resume Builder', 'briefcase', 'resume',
     'A designed, editable Word resume in four styles.'),
    ('ppt.ppt_generator', 'Presentations', 'presentation', 'ppt_download',
     'Up to 30 slides with notes, examples and captioned images.'),
]
TIPS = [
    'Upload a Word file to the Humanizer or Grammar Fixer: headings, tables and images stay in place.',
    'Deep mode makes two rewrites and keeps the more natural one. Use it for important work.',
    'Read the Writing Style Review first to see which sentences need the most help.',
    'Presentations at "Fully explanatory" detail add a worked example to nearly every slide.',
    'After building a resume, switch its design or colour and download again at no charge.',
    'The cost of every run is shown before you start, and failed runs are refunded automatically.',
]


def time_ago(moment, now=None):
    seconds = max(0, int(((now or datetime.now(timezone.utc)) - moment).total_seconds()))
    for size, unit in ((86400, 'day'), (3600, 'hour'), (60, 'minute')):
        if seconds >= size:
            count = seconds // size
            return f'{count} {unit}{"" if count == 1 else "s"} ago'
    return 'just now'


@dashboard_bp.route('/dashboard')
@login_required
def dashboard():
    now = datetime.now(timezone.utc)
    summary = usage_summary(current_user.id, now=now)
    for item in summary['recent']:
        item['ago'] = time_ago(item['when'], now)
    return render_template(
        'dashboard.html', user=current_user, summary=summary, month=now.strftime('%B'),
        groups=[('Rewrite and check', REWRITE_TOOLS), ('Create', CREATE_TOOLS)],
        tip=TIPS[now.toordinal() % len(TIPS)], tips=TIPS, short_price=short_price,
    )
