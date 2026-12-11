"""Render structured resume data as an editable, Word-native .docx in four designs.

Everything is real Word content (paragraph styles, tab stops, bullets, tables
for layout), so the person can edit any part in Microsoft Word, Google Docs or
LibreOffice.
"""

from io import BytesIO

from docx import Document
from docx.enum.table import WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from services.resume_service import ACCENTS, FONTS

SECTION_TITLES = {
    'summary': 'Profile', 'experience': 'Experience', 'education': 'Education',
    'projects': 'Projects', 'achievements': 'Achievements', 'certifications': 'Certifications',
    'skills': 'Skills', 'languages': 'Languages', 'references': 'References',
}
SIDEBAR_SECTIONS = ('skills', 'languages', 'certifications')
INK = RGBColor(0x1F, 0x29, 0x33)
MUTED = RGBColor(0x5B, 0x67, 0x70)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


def _rgb(hex_value):
    return RGBColor.from_string(hex_value)


def _tint(hex_value, amount=0.88):
    """A pale version of the accent for sidebar shading."""
    channels = [int(hex_value[i:i + 2], 16) for i in (0, 2, 4)]
    return ''.join(f'{round(c + (255 - c) * amount):02X}' for c in channels)


def _shade(cell, hex_fill):
    properties = cell._tc.get_or_add_tcPr()
    shading = OxmlElement('w:shd')
    shading.set(qn('w:val'), 'clear')
    shading.set(qn('w:color'), 'auto')
    shading.set(qn('w:fill'), hex_fill)
    properties.append(shading)


def _no_borders(table):
    properties = table._tbl.tblPr
    borders = OxmlElement('w:tblBorders')
    for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        element = OxmlElement(f'w:{edge}')
        element.set(qn('w:val'), 'nil')
        borders.append(element)
    properties.append(borders)


def _cell_margins(cell, cm):
    properties = cell._tc.get_or_add_tcPr()
    margins = OxmlElement('w:tcMar')
    for edge in ('top', 'left', 'bottom', 'right'):
        element = OxmlElement(f'w:{edge}')
        element.set(qn('w:w'), str(int(cm * 567)))
        element.set(qn('w:type'), 'dxa')
        margins.append(element)
    properties.append(margins)


def _bottom_rule(paragraph, hex_color, size=8):
    properties = paragraph._p.get_or_add_pPr()
    borders = OxmlElement('w:pBdr')
    bottom = OxmlElement('w:bottom')
    bottom.set(qn('w:val'), 'single')
    bottom.set(qn('w:sz'), str(size))
    bottom.set(qn('w:space'), '2')
    bottom.set(qn('w:color'), hex_color)
    borders.append(bottom)
    properties.append(borders)


class _Writer:
    def __init__(self, resume, style, accent):
        self.resume = resume
        self.style = style
        self.accent = ACCENTS.get(accent, ACCENTS['teal'])
        fonts = resume.get('fonts') or []
        self.heading_font, self.body_font = (fonts + list(FONTS[style][0]))[:2] if len(fonts) >= 2 \
            else FONTS[style][0]
        self.document = Document()
        section = self.document.sections[0]
        section.page_height, section.page_width = Cm(29.7), Cm(21.0)
        margin = Cm(1.6) if style in ('modern', 'executive') else Cm(2.0)
        section.left_margin = section.right_margin = margin
        section.top_margin = Cm(1.4) if style == 'executive' else Cm(1.8)
        section.bottom_margin = Cm(1.6)
        normal = self.document.styles['Normal']
        normal.font.name = self.body_font
        normal.element.rPr.rFonts.set(qn('w:eastAsia'), self.body_font)
        normal.font.size = Pt(10.5)
        normal.font.color.rgb = INK
        normal.paragraph_format.space_after = Pt(2)
        normal.paragraph_format.line_spacing = 1.1
        self.document.core_properties.title = f"{resume['full_name']} - Resume"
        self.document.core_properties.author = resume['full_name']

    # -- text helpers
    def para(self, container, text='', *, size=None, bold=False, italic=False, color=None,
             font=None, align=None, before=0, after=2, caps=False):
        paragraph = container.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(before)
        paragraph.paragraph_format.space_after = Pt(after)
        if align is not None:
            paragraph.alignment = align
        if text:
            self.run(paragraph, text, size=size, bold=bold, italic=italic, color=color, font=font, caps=caps)
        return paragraph

    def run(self, paragraph, text, *, size=None, bold=False, italic=False, color=None, font=None,
            caps=False):
        run = paragraph.add_run(text)
        run.bold, run.italic = bold, italic
        run.font.all_caps = caps
        if size:
            run.font.size = Pt(size)
        if color is not None:
            run.font.color.rgb = color
        if font:
            run.font.name = font
            run._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), font)
        return run

    def bullet(self, container, text, size=10.5):
        paragraph = container.add_paragraph(style='List Bullet')
        paragraph.paragraph_format.space_after = Pt(1)
        paragraph.paragraph_format.left_indent = Cm(0.55)
        self.run(paragraph, text, size=size)
        return paragraph

    def heading(self, container, title, *, sidebar=False):
        accent = _rgb(self.accent)
        if self.style == 'classic':
            paragraph = self.para(container, title, size=11.5, bold=True, color=accent,
                                  font=self.heading_font, before=10, after=4, caps=True)
            _bottom_rule(paragraph, self.accent, 6)
        elif self.style == 'minimal':
            paragraph = self.para(container, title, size=9.5, bold=True, color=MUTED,
                                  font=self.heading_font, before=12, after=4, caps=True)
        elif self.style == 'executive':
            paragraph = self.para(container, title, size=12, bold=True, color=accent,
                                  font=self.heading_font, before=10, after=3)
            _bottom_rule(paragraph, 'BFC5CA', 4)
        else:  # modern
            paragraph = self.para(container, title, size=10.5 if sidebar else 12, bold=True,
                                  color=accent, font=self.heading_font, before=10, after=4,
                                  caps=sidebar)
        return paragraph

    def dated_line(self, container, left, right, *, width_cm, size=10.5, bold=True):
        paragraph = container.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(6)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.tab_stops.add_tab_stop(Cm(width_cm), WD_TAB_ALIGNMENT.RIGHT)
        self.run(paragraph, left, size=size, bold=bold, font=self.heading_font)
        if right:
            self.run(paragraph, '\t' + right, size=9.5, color=MUTED)
        return paragraph

    # -- sections
    def contact_items(self):
        r = self.resume
        return [item for item in (r['email'], r['phone'], r['location'], *r['links']) if item]

    def section(self, container, name, width_cm):
        r = self.resume
        if name == 'summary' and r['summary']:
            self.heading(container, SECTION_TITLES[name])
            self.para(container, r['summary'], after=4)
        elif name == 'experience' and r['experience']:
            self.heading(container, SECTION_TITLES[name])
            for job in r['experience']:
                dates = ' – '.join(part for part in (job['start'], job['end']) if part)
                self.dated_line(container, job['role'] or job['organisation'], dates, width_cm=width_cm)
                org = ', '.join(part for part in (job['organisation'], job['location']) if part)
                if job['role'] and org:
                    self.para(container, org, italic=True, color=MUTED, size=10, after=2)
                for item in job['bullets']:
                    self.bullet(container, item)
        elif name == 'education' and r['education']:
            self.heading(container, SECTION_TITLES[name])
            for school in r['education']:
                dates = ' – '.join(part for part in (school['start'], school['end']) if part)
                self.dated_line(container, school['qualification'] or school['institution'], dates,
                                width_cm=width_cm)
                place = ', '.join(part for part in (school['institution'], school['location']) if part)
                if school['qualification'] and place:
                    self.para(container, place, italic=True, color=MUTED, size=10, after=1)
                if school['details']:
                    self.para(container, school['details'], size=10, after=2)
        elif name == 'projects' and r['projects']:
            self.heading(container, SECTION_TITLES[name])
            for project in r['projects']:
                paragraph = self.para(container, after=3)
                self.run(paragraph, project['name'], bold=True, font=self.heading_font)
                if project['description']:
                    self.run(paragraph, ' – ' + project['description'])
        elif name in ('achievements', 'certifications', 'references') and r[name]:
            self.heading(container, SECTION_TITLES[name])
            for item in r[name]:
                if name == 'references':
                    self.para(container, item, after=3)
                else:
                    self.bullet(container, item)
        elif name == 'skills' and r['skills']:
            self.heading(container, SECTION_TITLES[name])
            for group in r['skills']:
                paragraph = self.para(container, after=2)
                if group['group']:
                    self.run(paragraph, group['group'] + ': ', bold=True)
                self.run(paragraph, ', '.join(group['items']))
        elif name == 'languages' and r['languages']:
            self.heading(container, SECTION_TITLES[name])
            self.para(container, ', '.join(r['languages']), after=2)

    def sidebar_section(self, cell, name):
        r = self.resume
        if not r.get(name):
            return
        self.heading(cell, SECTION_TITLES[name], sidebar=True)
        if name == 'skills':
            for group in r['skills']:
                if group['group']:
                    self.para(cell, group['group'], bold=True, size=9.5, after=1, before=3)
                for item in group['items']:
                    self.para(cell, item, size=9.5, after=0)
        else:
            for item in r[name]:
                self.para(cell, item, size=9.5, after=2)

    # -- layouts
    def classic(self):
        doc, r = self.document, self.resume
        center = WD_ALIGN_PARAGRAPH.CENTER
        self.para(doc, r['full_name'], size=24, bold=True, font=self.heading_font, align=center, after=0)
        self.para(doc, r['headline'], size=12, color=_rgb(self.accent), align=center, after=2)
        self.para(doc, '  ·  '.join(self.contact_items()), size=9.5, color=MUTED, align=center, after=6)
        for name in r['section_order']:
            self.section(doc, name, 17.0)

    def minimal(self):
        doc, r = self.document, self.resume
        self.para(doc, r['full_name'], size=26, font=self.heading_font, after=0)
        self.para(doc, r['headline'], size=12, color=_rgb(self.accent), after=2)
        self.para(doc, '   |   '.join(self.contact_items()), size=9.5, color=MUTED, after=10)
        for name in r['section_order']:
            self.section(doc, name, 17.0)

    def executive(self):
        doc, r = self.document, self.resume
        banner = doc.add_table(rows=1, cols=1)
        banner.alignment = WD_TABLE_ALIGNMENT.CENTER
        _no_borders(banner)
        cell = banner.cell(0, 0)
        _shade(cell, self.accent)
        _cell_margins(cell, 0.5)
        cell.paragraphs[0].paragraph_format.space_after = Pt(0)
        self.run(cell.paragraphs[0], r['full_name'], size=24, bold=True, color=WHITE, font=self.heading_font)
        self.para(cell, r['headline'], size=12.5, color=WHITE, after=4)
        self.para(cell, '   ·   '.join(self.contact_items()), size=9.5, color=WHITE, after=0)
        self.para(doc, after=2)
        for name in r['section_order']:
            self.section(doc, name, 17.8)

    def modern(self):
        doc, r = self.document, self.resume
        layout = doc.add_table(rows=1, cols=2)
        _no_borders(layout)
        layout.autofit = False
        # The shaded sidebar runs the full page height; a longer resume simply grows onto page two.
        layout.rows[0].height = Cm(24.9)  # plus 0.9 cm of cell margins
        layout.rows[0].height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        side, main = layout.cell(0, 0), layout.cell(0, 1)
        side.width, main.width = Cm(5.6), Cm(12.2)
        for column, width in zip(layout.columns, (Cm(5.6), Cm(12.2))):
            column.width = width
        _shade(side, _tint(self.accent))
        _cell_margins(side, 0.45)
        _cell_margins(main, 0.45)
        side.paragraphs[0].paragraph_format.space_after = Pt(0)
        self.run(side.paragraphs[0], 'CONTACT', size=10.5, bold=True, color=_rgb(self.accent),
                 font=self.heading_font)
        for item in self.contact_items():
            self.para(side, item, size=9.5, after=2)
        for name in SIDEBAR_SECTIONS:
            self.sidebar_section(side, name)
        main.paragraphs[0].paragraph_format.space_after = Pt(0)
        self.run(main.paragraphs[0], r['full_name'], size=24, bold=True, color=_rgb(self.accent),
                 font=self.heading_font)
        self.para(main, r['headline'], size=12.5, color=MUTED, after=6)
        for name in r['section_order']:
            if name not in SIDEBAR_SECTIONS:
                self.section(main, name, 11.2)
        # Word keeps a paragraph after a table; make it tiny so it never adds a page.
        tail = doc.add_paragraph()
        tail.paragraph_format.space_before = tail.paragraph_format.space_after = Pt(0)
        tail.paragraph_format.line_spacing = Pt(1)
        self.run(tail, '', size=1)

    def render(self):
        getattr(self, self.style)()
        output = BytesIO()
        self.document.save(output)
        output.seek(0)
        return output


def render_resume_docx(resume, style, accent):
    return _Writer(resume, style, accent).render()
