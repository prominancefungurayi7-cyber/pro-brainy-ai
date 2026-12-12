"""Shared rules for natural, human-sounding writing.

The same list of machine-writing "tells" drives three things:
  * the instructions every writing prompt gives the model,
  * a deterministic score used to pick the best of several rewrites,
  * a report of the tells that survived, used for one targeted revision.
Keeping them in one place means the prompt and the checker never disagree.
"""

import re
import statistics
from difflib import SequenceMatcher

# Words and phrases that appear far more often in model output than in
# ordinary human prose. Matching is case-insensitive on word boundaries.
AI_VOCABULARY = (
    'delve', 'delves', 'delving', 'tapestry', 'testament', 'realm', 'landscape',
    'pivotal', 'crucial', 'paramount', 'vital', 'robust', 'seamless', 'seamlessly',
    'leverage', 'leveraging', 'harness', 'harnessing', 'foster', 'fostering',
    'unlock', 'unlocking', 'unleash', 'elevate', 'empower', 'empowering',
    'embark', 'navigate the', 'navigating the', 'underscore', 'underscores',
    'showcase', 'showcases', 'showcasing', 'ever-evolving', 'rapidly evolving',
    'ever-changing', 'game-changer', 'game changer', 'cutting-edge', 'holistic',
    'synergy', 'paradigm', 'multifaceted', 'myriad', 'plethora', 'intricate',
    'intricacies', 'meticulous', 'meticulously', 'commendable', 'noteworthy',
    'transformative', 'unprecedented', 'groundbreaking', 'in the realm of',
    'a testament to', 'stands as', 'serves as a', 'plays a crucial role',
    'plays a vital role', 'plays a pivotal role', 'it is important to note',
    "it's important to note", 'it is worth noting', "it's worth noting",
    "in today's world", "in today's fast-paced", 'in this day and age',
    'at the end of the day', 'when it comes to', 'a wide range of',
    'a deep dive', 'dive into', 'shed light on', 'pave the way', 'paving the way',
    'the power of', 'the importance of', 'in summary', 'in conclusion',
    'to sum up', 'ultimately,', 'overall,', 'navigate', 'resonate', 'resonates',
    'streamline', 'streamlines', 'streamlining', 'bustling', 'vibrant',
    # Inflated academic register that detectors and readers flag as generated.
    'profound', 'profoundly', 'exacerbate', 'exacerbating', 'utilize', 'utilise',
    'utilizing', 'utilising', 'facilitate', 'facilitating', 'thereby', 'nuanced',
    'encompass', 'encompassing', 'bolster', 'bolstering', 'cornerstone', 'catalyst',
    'garner', 'endeavor', 'endeavour', 'amidst', 'drastically', 'acutely',
    'exceptionally', 'inextricably', 'precipitate', 'engender', 'engenders',
    'a critical role', 'a key role', 'serves as', 'serving as',
    # Padding that careful writers cut.
    'in order to', 'due to the fact that', 'a variety of', 'it is essential to',
    'it is crucial to', 'plays an important role', 'in the modern world',
)

# Transitions that models stack at the start of sentences.
STOCK_OPENERS = (
    'furthermore', 'moreover', 'additionally', 'in addition', 'consequently',
    'thus', 'hence', 'therefore', 'notably', 'importantly', 'ultimately',
    'overall', 'in conclusion', 'in summary', 'firstly', 'secondly', 'lastly',
    'in essence', 'indeed', 'interestingly',
)

_VOCAB_RE = re.compile(
    r'(?<![\w-])(?:' + '|'.join(re.escape(term) for term in sorted(AI_VOCABULARY, key=len, reverse=True))
    + r')(?:s|es|d|ed|ing)?(?![\w-])',
    re.IGNORECASE,
)
_OPENER_RE = re.compile(
    r'(?:^|[.!?]["\')\]]?\s+)(' + '|'.join(re.escape(term) for term in STOCK_OPENERS) + r')\b,?',
    re.IGNORECASE,
)
# "A, B, and C" - a list of three short items, the reflexive model rhythm.
_TRIAD_RE = re.compile(r'\b[\w-]+(?: [\w-]+){0,2}, [\w-]+(?: [\w-]+){0,2},? and [\w-]+', re.IGNORECASE)
_NOT_ONLY_RE = re.compile(r"\bnot (?:only|just|merely)\b[^.!?]{0,80}\bbut(?: also)?\b", re.IGNORECASE)
_SENTENCE_RE = re.compile(r'[^.!?\n]+[.!?]*')
_WORD_RE = re.compile(r"[A-Za-z0-9']+")

NATURAL_WRITING_RULES = (
    'Write the way a thoughtful, skilled person writes, not the way an AI assistant does. '
    'Vary sentence length on purpose: mix some short, direct sentences with longer ones, and '
    'vary how sentences begin. Short sentences must still read as complete, natural speech, '
    'never clipped or headline-like. Prefer concrete, specific verbs and plain words. Use active voice '
    'unless the passive is clearly better. Do not use these overused words or phrases: '
    'delve, tapestry, testament, realm, landscape, pivotal, crucial, vital, robust, seamless, '
    'leverage, harness, foster, unlock, unleash, elevate, empower, embark, navigate, underscore, '
    'showcase, ever-evolving, game-changer, cutting-edge, holistic, multifaceted, myriad, '
    'plethora, intricate, meticulous, transformative, unprecedented, "plays a crucial role", '
    '"it is important to note", "in today\'s world", "when it comes to", "in conclusion" '
    '(a word used in its literal or technical sense, such as "vital signs", may stay). '
    'Do not open sentences with stock transitions such as Furthermore, Moreover, Additionally, '
    'Consequently, Ultimately or Overall; connect ideas through the sentences themselves. '
    'Avoid reflexive lists of three, "not only ... but also" constructions, '
    'rhetorical questions that you answer yourself, and a summarising sentence at the end of '
    'every paragraph. Do not use em dashes or spaced en dashes as punctuation; use commas, '
    'full stops, colons or brackets. '
    'Avoid inflated words such as profound, exacerbate, utilize, facilitate, thereby, '
    'bolster, cornerstone, drastically and acutely when a plain word says the same. '
    'Keep the logic between sentences visible: keep or add words such as because, so, '
    'but, although, which and when where the original links two ideas, instead of '
    'chopping the text into a string of short separate statements. '
    'Say things directly: "to" not "in order to", "because" not "due to the fact that", '
    '"use" not "utilize", and a verb instead of a noun phrase ("decide" not "make a '
    'decision"). Do not pair near-synonyms ("clear and concise", "each and every"). Do not '
    'start several sentences in a row the same way, and do not start most sentences with '
    '"This", "These" or "The". Prefer specific detail over vague words such as various, '
    'numerous, significant or aspects. '
)
# The language and spelling of the source are part of its voice.
SAME_LANGUAGE_RULE = (
    'Write in the same language as the original. Keep its spelling conventions: British '
    'spelling (colour, organise, centre, programme) stays British and American spelling '
    'stays American. '
)
# Zimbabwean schools and most local readers use British English.
BRITISH_ENGLISH_RULE = (
    'Use British English spelling and conventions (colour, organise, centre, programme), as '
    'Zimbabwean schools do. '
)

HUMANIZE_RULES = (
    'Work sentence by sentence: understand what each one says, then say it the way a '
    'knowledgeable person would explain it to a colleague, in fresh wording and a fresh '
    'sentence shape. '
    + NATURAL_WRITING_RULES
    + SAME_LANGUAGE_RULE
    + 'Keep every idea, point and example from the original: do not summarise, merge points '
    'away or drop detail, and keep the length close to the original. Keep the meaning, facts, '
    'names, numbers, citations, quotations, degree of certainty and the register of the '
    'original (academic stays academic, casual stays casual). Use contractions only where the '
    'register allows them. Rewrite the sentence structure, not just individual words. Do not '
    'add facts, examples, anecdotes or opinions, and do not insert deliberate errors or typos. '
)


# Few-shot examples for the humanizer: short before/after pairs in three
# registers. They show the change wanted (plain wording, varied rhythm, visible
# logic, same facts and numbers, same register and length) and are kept on one
# line so prompts that end with a JSON line are not disturbed. Every "after"
# text must pass this module's own checks (see tests/test_humanize_examples).
HUMANIZE_EXAMPLE_PAIRS = (
    (
        "In today's rapidly evolving educational landscape, it is important to note that "
        'formative assessment plays a crucial role in fostering student learning. Moreover, '
        'research indicates that timely feedback can significantly enhance academic '
        'performance by up to 20%.',
        'Formative assessment helps students learn because it shows them, while a course is '
        'still running, what they have understood and what they have not. Research suggests '
        'that feedback given promptly can raise academic performance by as much as 20%.',
    ),
    (
        'The new system leverages cutting-edge technology to provide a seamless user '
        'experience. Additionally, it facilitates the efficient management of orders, thereby '
        'reducing processing time from 48 hours to 6 hours.',
        'The new system is designed to be easy to use. Staff can manage orders much faster '
        'with it, and processing now takes 6 hours where it used to take 48.',
    ),
    (
        'Embarking on this journey of learning to cook has been a truly transformative '
        'experience for me. Not only did I discover new recipes, but I also gained a profound '
        'appreciation for the effort my mother puts into every meal.',
        'Learning to cook has changed me more than I expected. I found plenty of new recipes, '
        'but the bigger surprise was realising how much work my mother puts into every meal.',
    ),
)
HUMANIZE_EXAMPLES = (
    'STYLE EXAMPLES. They show only the kind of change wanted, in three registers: academic, '
    'workplace and personal. Never copy their wording, topics or facts into your answer, and '
    'keep the language, register and length of the text you are given. '
    + ' '.join(f'Example {number}. Before: "{before}" After: "{after}"'
               for number, (before, after) in enumerate(HUMANIZE_EXAMPLE_PAIRS, 1))
    + ' '
)
_EXAMPLE_NGRAM = 5


def _ngrams(text, size=_EXAMPLE_NGRAM):
    words = [word.casefold() for word in _WORD_RE.findall(text or '')]
    return {tuple(words[i:i + size]) for i in range(len(words) - size + 1)}


_EXAMPLE_NGRAMS = frozenset().union(*(_ngrams(after) for _, after in HUMANIZE_EXAMPLE_PAIRS))


def borrows_example_wording(source, text):
    """True when text repeats a run of words from an example that the source does not have."""
    return bool((_ngrams(text) & _EXAMPLE_NGRAMS) - _ngrams(source))


def sentences(text):
    return [s.strip() for s in _SENTENCE_RE.findall(text or '') if _WORD_RE.search(s)]


def _word_count(text):
    return len(_WORD_RE.findall(text or ''))


def content_word_count(text):
    """Words that carry content: filler phrases and stock openers are not counted.

    A good humanized rewrite drops filler such as "In today's rapidly evolving
    landscape" or "it is important to note that", so it is legitimately shorter
    than the source. Length checks compare against this count, not the raw one.
    """
    text = text or ''
    filler = sum(_word_count(m.group(0)) for m in _VOCAB_RE.finditer(text))
    filler += sum(_word_count(m.group(1)) for m in _OPENER_RE.finditer(text))
    return max(1, _word_count(text) - filler)


def word_range(source):
    """(minimum, maximum) word count for a faithful rewrite of source."""
    return round(content_word_count(source) * 0.85), round(_word_count(source) * 1.15)


def ai_tells(text):
    """Return the machine-writing patterns found in text, for scoring and revision."""
    text = text or ''
    vocab = sorted({match.group(0).casefold() for match in _VOCAB_RE.finditer(text)})
    openers = sorted({match.group(1).casefold() for match in _OPENER_RE.finditer(text)})
    lengths = [_word_count(sentence) for sentence in sentences(text)]
    uniform = False
    if len(lengths) >= 4:
        mean = statistics.mean(lengths)
        uniform = mean > 0 and statistics.pstdev(lengths) / mean < 0.25
    return {
        'vocabulary': vocab,
        'openers': openers,
        'triads': len(_TRIAD_RE.findall(text)),
        'not_only': len(_NOT_ONLY_RE.findall(text)),
        'em_dashes': dash_count(text),
        'uniform_rhythm': uniform,
    }


def dash_count(text):
    """Em dashes, plus spaced en dashes and double hyphens used the same way."""
    text = text or ''
    return text.count('\u2014') + text.count(' \u2013 ') + text.count(' -- ')


_PREFACE_RE = re.compile(
    r'^(?:(?:sure|certainly|okay|of course)[,!.]?\s*)?'
    r'(?:here(?:\'s| is| are)[^\n]{0,80}|(?:rewritten|revised|corrected|humani[sz]ed|proofread)'
    r'(?: version| text)?)\s*:\s*\n+', re.IGNORECASE)
_LABEL_RE = re.compile(r'^(?:TEXT|OUTPUT|ANSWER|DRAFT|REWRITE)\s*:\s*', re.IGNORECASE)


def tidy_output(text, source=None):
    """The model's answer without wrapping it may add: fences, a preface, JSON quotes.

    Prompts send the input as a JSON string, so a model sometimes answers in the
    same form ("..." with \\n escapes). That wrapping is removed; the words are not.
    """
    if not isinstance(text, str):
        return text
    out = text.strip()
    if out.startswith('```'):
        out = out.split('\n', 1)[-1] if '\n' in out else ''
        out = out.rsplit('```', 1)[0].strip()
    out = _PREFACE_RE.sub('', out, count=1).strip()
    out = _LABEL_RE.sub('', out, count=1).strip()
    src = (source or '').strip()
    if len(out) >= 2 and out[0] == out[-1] == '"' and not src.startswith('"'):
        try:
            import json
            decoded = json.loads(out)
            out = decoded.strip() if isinstance(decoded, str) else out[1:-1].strip()
        except ValueError:
            out = out[1:-1].strip()
    if '\\n' in out and '\n' not in out and '\n' in src:
        out = out.replace('\\n', '\n')
    return out


def strip_markdown(text):
    """Plain text from a model answer that used Markdown headings or emphasis."""
    if not isinstance(text, str):
        return text
    lines = []
    for line in text.split('\n'):
        line = re.sub(r'^\s{0,3}#{1,6}\s+', '', line)
        line = re.sub(r'\*\*(.+?)\*\*|__(.+?)__', lambda m: m.group(1) or m.group(2), line)
        line = re.sub(r'(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])', r'\1', line)
        lines.append(line.rstrip())
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def burstiness(text):
    """Coefficient of variation of sentence length; human prose is usually higher."""
    lengths = [_word_count(sentence) for sentence in sentences(text)]
    if len(lengths) < 2:
        return 0.0
    mean = statistics.mean(lengths)
    return statistics.pstdev(lengths) / mean if mean else 0.0


def humanness_score(source, candidate):
    """Higher is better. Rewards natural rhythm, penalises tells and lost content."""
    tells = ai_tells(candidate)
    source_tells = ai_tells(source)
    score = 0.0
    score -= 2.0 * len(tells['vocabulary'])
    score -= 1.5 * len(tells['openers'])
    score -= 0.75 * max(0, tells['triads'] - 1)
    score -= 1.0 * tells['not_only']
    score -= 1.0 * max(0, tells['em_dashes'] - source_tells['em_dashes'])
    score -= 1.0 if tells['uniform_rhythm'] else 0.0
    score -= 2.0 if is_choppy(source, candidate) else 0.0
    score += min(burstiness(candidate), 0.8) * 2.5

    source_words = max(1, _word_count(source))
    if source_words >= 25:
        # Shrinking below the source's real content usually means ideas were dropped.
        content_ratio = _word_count(candidate) / content_word_count(source)
        ratio = _word_count(candidate) / source_words
        if content_ratio < 0.85:
            score -= (0.85 - content_ratio) * 15
        elif ratio > 1.3:
            score -= (ratio - 1.3) * 10

    if SequenceMatcher(None, source.casefold(), candidate.casefold()).ratio() > 0.92:
        score -= 1.5
    return score


def length_is_faithful(source, candidate, *, low=0.7, high=1.6):
    """Reject rewrites that clearly dropped or padded content.

    The lower bound is measured against the source's content words, so removing
    filler is allowed; the upper bound against its full length.
    """
    source_words = _word_count(source)
    if source_words < 25:
        return True
    words = _word_count(candidate)
    return words >= low * content_word_count(source) and words <= high * source_words


def _mean_sentence_words(text):
    lengths = [_word_count(sentence) for sentence in sentences(text)]
    return statistics.mean(lengths) if lengths else 0.0


def is_choppy(source, text):
    """True when a rewrite broke flowing prose into a run of short statements."""
    if source is None or len(sentences(text)) < 4:
        return False
    before, after = _mean_sentence_words(source), _mean_sentence_words(text)
    return after < 11 and before >= 15 and after < 0.6 * before


def revision_notes(text, source=None):
    """Plain-language list of the tells still present, or '' when there are none worth fixing."""
    tells = ai_tells(text)
    notes = []
    if tells['em_dashes'] > (ai_tells(source)['em_dashes'] if source is not None else 0):
        notes.append('replace the dashes used as punctuation (em dashes or spaced en dashes) '
                     'with commas, full stops, colons or brackets')
    if is_choppy(source, text):
        notes.append('the text is broken into too many short statements; join related '
                     'sentences with words such as because, so, which or although so the '
                     'reasoning flows, while keeping some short sentences for variety')
    if tells['vocabulary']:
        notes.append('replace these overused words or phrases unless one is used literally '
                     'or as a technical term: ' + ', '.join(tells['vocabulary'][:15]))
    if tells['openers']:
        notes.append('stop opening sentences with: ' + ', '.join(tells['openers']))
    if tells['triads'] > 1:
        notes.append('break up the repeated lists of three')
    if tells['not_only']:
        notes.append('rewrite the "not only ... but also" constructions')
    if tells['uniform_rhythm']:
        notes.append('the sentences are all a similar length; mix short and long sentences')
    return '; '.join(notes)


# Proofreading must fix the writer's text, not replace it with model prose.
GRAMMAR_RULES = (
    'Fix spelling, grammar, punctuation, capitalisation, agreement and tense errors. '
    'If a sentence does not make sense (a missing or wrong word, a broken or run-on '
    "structure), repair it with the smallest change that makes the writer's intended "
    'meaning clear. Leave sentences that are already correct exactly as they are. '
    "This is proofreading, not a rewrite: keep the writer's own words, voice, sentence "
    'lengths and level of formality. Do not rephrase for style, do not add, remove or '
    'reorder ideas, and do not add introductions, summaries or transitions. Do not '
    'introduce stock transitions (Furthermore, Moreover, Additionally, In conclusion), em '
    'dashes, or words such as delve, crucial, vital, robust, leverage, foster, seamless, '
    'pivotal, showcase or tapestry unless the text already uses them. Keep names, numbers, '
    'citations, quotations and the degree of certainty unchanged. Keep the text in its own '
    'language and spelling variety: British spellings such as colour, organise, centre and '
    'programme are correct, not errors, and so are American ones. '
)


def introduced_tells(source, candidate):
    """Machine-writing patterns present in candidate that the source did not have."""
    before, after = ai_tells(source), ai_tells(candidate)
    found = [word for word in after['vocabulary'] if word not in before['vocabulary']]
    found += [opener for opener in after['openers'] if opener not in before['openers']]
    if after['em_dashes'] > before['em_dashes']:
        found.append('dashes')
    if after['not_only'] > before['not_only']:
        found.append('"not only ... but also"')
    return found


def edit_similarity(source, candidate):
    """Share of the source's wording kept in candidate, word by word (0 to 1)."""
    a = _WORD_RE.findall((source or '').casefold())
    b = _WORD_RE.findall((candidate or '').casefold())
    if not a and not b:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def is_light_correction(source, candidate, *, min_similarity=0.6):
    """True when candidate corrects source without rewriting it or adding AI-style wording."""
    if introduced_tells(source, candidate):
        return False
    source_words, words = _word_count(source), _word_count(candidate)
    if abs(words - source_words) > max(4, 0.2 * source_words):
        return False
    return source_words < 3 or edit_similarity(source, candidate) >= min_similarity
