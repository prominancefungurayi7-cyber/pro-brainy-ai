"""Grammar Fixer: proofreading that keeps the writer's own words.

It runs on the humanizer's engine in grammar mode. Each correction is checked
before it is used: numbers, names and links must survive, most of the writer's
wording must stay, and no machine-writing patterns (stock transitions, AI
vocabulary, em dashes) may be added. A correction that fails is retried once and
otherwise the original text is kept.
"""

from io import BytesIO

import docx

from services.humanizer_service import (
    GRAMMAR, DocumentHumanizationError, humanize_docx, humanize_docx_progress, humanize_text,
)

__all__ = ['DocumentHumanizationError', 'correct_docx', 'correct_docx_progress',
           'fix_grammar', 'text_to_docx']


def fix_grammar(text):
    """Return the corrected text with how many paragraphs changed."""
    return humanize_text(text, mode=GRAMMAR)


def correct_docx_progress(content):
    return humanize_docx_progress(content, mode=GRAMMAR)


def correct_docx(content):
    return humanize_docx(content, mode=GRAMMAR)


def text_to_docx(text):
    """A plain Word document of text, one paragraph per line (used for PDFs)."""
    document = docx.Document()
    for line in (text or '').replace('\r\n', '\n').split('\n'):
        document.add_paragraph(line)
    output = BytesIO()
    document.save(output)
    output.seek(0)
    return output
