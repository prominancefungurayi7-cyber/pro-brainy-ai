"""Bounded Wikimedia diagram search for generated presentations.

The pictures in the matching English Wikipedia article are tried first: they
are chosen by editors to teach the subject (for example the diagram in
"Dilation (morphology)"). Commons full-text search is the fallback. Only
Commons-hosted files with an open license are ever used.

Only image thumbnails returned by the Commons API are fetched. Missing or
uncertain license/relevance information produces no image, letting the
presentation renderer use its own editable visual instead.
"""

import html
import json
import re
from dataclasses import dataclass
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image, UnidentifiedImageError


API_ENDPOINT = 'https://commons.wikimedia.org/w/api.php'
WIKIPEDIA_ENDPOINT = 'https://en.wikipedia.org/w/api.php'
ARTICLE_IMAGES = 6
MIN_SIDE = 150
API_MAX_BYTES = 256_000
IMAGE_MAX_BYTES = 3_000_000
IMAGE_MAX_PIXELS = 8_000_000
REQUEST_TIMEOUT_SECONDS = 5
SEARCH_RESULTS = 12
PICTURE_FILTER = 'filetype:bitmap|drawing'
MAX_IMAGE_DOWNLOADS = 2
USER_AGENT = (
    'ProBrainyAI-PresentationBot/1.0 '
    '(https://pro-brainy-ai-toolkit-vgvz.onrender.com/)'
)

# Pictures and diagrams only: scanned books, papers and documents are not
# illustrations even when their titles match the topic.
PICTURE_MIMES = {'image/png', 'image/jpeg', 'image/svg+xml', 'image/gif', 'image/webp'}
_DOCUMENT_TITLE_RE = re.compile(
    r'\b(?:title page|cover|book|thesis|dissertation|journal|paper|report|document|pdf|scan|'
    r'page \d+|p\. ?\d+|vol\.? ?\d+|volume|proceedings|catalogue|catalog|manuscript|'
    r'newspaper|magazine|letter|certificate|patent)\b', re.IGNORECASE)
# Interface pictures that appear on article pages but illustrate nothing.
_ICON_RE = re.compile(
    r'(?:icon|logo|symbol|ambox|question[ _]book|wiki|commons|padlock|oojs|portal|'
    r'edit-|stub|flag[ _]of|crystal|nuvola|disambig|lock-|red[ _]pencil|folder|sound|'
    r'protection|shackle|magnify|speaker|increase|decrease|steady)',
    re.IGNORECASE)
_LICENSE_RE = re.compile(r'^CC BY(?:-SA)? [234]\.0$', re.IGNORECASE)
_STOP_WORDS = {'and', 'the', 'for', 'with', 'from', 'into', 'diagram', 'chart',
               'process', 'illustration', 'overview', 'visual', 'showing'}


@dataclass(frozen=True)
class DiagramImage:
    image_bytes: bytes
    title: str
    attribution: str
    license: str
    license_url: str
    source_url: str
    description: str = ''


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


_OPENER = build_opener(_NoRedirect)


def _plain_text(value, limit=180):
    """Reduce Commons HTML metadata to one safe line for slide credits."""
    if not isinstance(value, str):
        return ''
    without_tags = re.sub(r'<[^>]*>', ' ', value)
    text = re.sub(r'[\x00-\x1f\x7f\ud800-\udfff\ufffe\uffff]', ' ', html.unescape(without_tags))
    return ' '.join(text.split())[:limit]


def _metadata_value(metadata, key):
    entry = metadata.get(key, {}) if isinstance(metadata, dict) else {}
    return _plain_text(entry.get('value', '')) if isinstance(entry, dict) else ''


def _allowed_media_url(url):
    if not isinstance(url, str):
        return False
    parts = urlsplit(url)
    path = unquote(parts.path)
    return bool(
        parts.scheme == 'https'
        and parts.netloc in {'upload.wikimedia.org', 'thumb.wikimedia.org'}
        and not parts.username and not parts.password
        and not parts.query and not parts.fragment
        and path.startswith('/wikipedia/commons/')
        and all(segment not in {'.', '..'} for segment in path.split('/'))
        and '\\' not in path
    )


def _fetch_bounded(url, max_bytes):
    """Never follow redirects; cap response size before reading into memory."""
    request = Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'image/png,image/jpeg,application/json'})
    with _OPENER.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        reported_size = response.headers.get('Content-Length')
        if reported_size and reported_size.isdigit() and int(reported_size) > max_bytes:
            raise ValueError('Response is too large.')
        content = response.read(max_bytes + 1)
        if len(content) > max_bytes:
            raise ValueError('Response is too large.')
        return content, response.headers.get('Content-Type', '').split(';', 1)[0].lower()


def _api_json(endpoint, parameters):
    payload, content_type = _fetch_bounded(endpoint + '?' + urlencode(parameters), API_MAX_BYTES)
    if content_type and content_type != 'application/json':
        return {}
    parsed = json.loads(payload)
    return parsed if isinstance(parsed, dict) else {}


def _wikipedia_pages(query):
    """Commons file pages for the pictures in the best matching Wikipedia article, in page order."""
    found = _api_json(WIKIPEDIA_ENDPOINT, {
        'action': 'query', 'format': 'json', 'formatversion': '2', 'list': 'search',
        'srsearch': query, 'srlimit': '1', 'srnamespace': '0',
    })
    results = (found.get('query') or {}).get('search') if isinstance(found.get('query'), dict) else None
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return []
    article = results[0].get('title')
    # The article must be about the query, not merely mention it.
    if not isinstance(article, str) or not _relevant(query, article, needed=1):
        return []
    parsed = _api_json(WIKIPEDIA_ENDPOINT, {
        'action': 'parse', 'format': 'json', 'formatversion': '2', 'page': article,
        'prop': 'images', 'redirects': '1',
    })
    names = (parsed.get('parse') or {}).get('images') if isinstance(parsed.get('parse'), dict) else None
    if not isinstance(names, list):
        return []
    names = [name for name in names
             if isinstance(name, str) and not _ICON_RE.search(name)
             and name.rsplit('.', 1)[-1].casefold() in {'png', 'jpg', 'jpeg', 'svg'}][:ARTICLE_IMAGES]
    if not names:
        return []
    info = _api_json(API_ENDPOINT, {
        'action': 'query', 'format': 'json', 'formatversion': '2',
        'titles': '|'.join('File:' + name.replace('_', ' ') for name in names),
        'prop': 'imageinfo', 'iiprop': 'url|mime|size|extmetadata', 'iiurlwidth': '1200',
    })
    pages = (info.get('query') or {}).get('pages') if isinstance(info.get('query'), dict) else None
    if not isinstance(pages, list):
        return []
    order = {'File:' + name.replace('_', ' '): index for index, name in enumerate(names)}
    pages = [page for page in pages if isinstance(page, dict) and page.get('title') in order]
    return sorted(pages, key=lambda page: order[page['title']])


def _query_pages(query):
    parameters = urlencode({
        'action': 'query',
        'format': 'json',
        'formatversion': '2',
        'generator': 'search',
        'gsrnamespace': '6',
        'gsrsearch': query,
        'gsrlimit': str(SEARCH_RESULTS),
        'prop': 'imageinfo',
        'iiprop': 'url|mime|size|extmetadata',
        'iiurlwidth': '1200',
    })
    payload, content_type = _fetch_bounded(API_ENDPOINT + '?' + parameters, API_MAX_BYTES)
    if content_type and content_type != 'application/json':
        return []
    parsed = json.loads(payload)
    if not isinstance(parsed, dict) or not isinstance(parsed.get('query'), dict):
        return []
    pages = parsed['query'].get('pages', [])
    if not isinstance(pages, list):
        return []
    pages = [page for page in pages if isinstance(page, dict)]
    return sorted(pages, key=lambda page: (
        page.get('index') if isinstance(page.get('index'), int) else SEARCH_RESULTS + 1
    ))


def _license_details(metadata):
    name = _metadata_value(metadata, 'LicenseShortName')
    if not name:
        return None
    if name.casefold() in {'cc0', 'cc0 1.0', 'public domain', 'pd'}:
        return name, _metadata_value(metadata, 'LicenseUrl')
    if not _LICENSE_RE.fullmatch(name):
        return None
    url = _metadata_value(metadata, 'LicenseUrl')
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.netloc != 'creativecommons.org':
        return None
    if not (parts.path.startswith('/licenses/by/') or parts.path.startswith('/licenses/by-sa/')):
        return None
    return name, url


def _relevant(query, title, needed=2):
    terms = [
        term for term in re.findall(r'[a-z0-9]+', query.casefold())
        if len(term) >= 4 and term not in _STOP_WORDS
    ]
    if not terms:
        return False
    title_terms = set(re.findall(r'[a-z0-9]+', title.casefold()))
    return sum(term in title_terms for term in set(terms)) >= min(needed, len(set(terms)))


def _valid_image(payload, content_type):
    if content_type not in {'image/png', 'image/jpeg'}:
        return False
    try:
        with Image.open(BytesIO(payload)) as image:
            if image.format not in {'PNG', 'JPEG'}:
                return False
            if image.width * image.height > IMAGE_MAX_PIXELS:
                return False
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return False
    return True


def find_diagram(query):
    """Return one relevant, credited diagram or None if retrieval is unsafe."""
    if not isinstance(query, str):
        return None
    cleaned_query = ' '.join(query.split())[:100]
    if not cleaned_query or not _relevant(cleaned_query, cleaned_query):
        return None
    try:
        article_pages = _wikipedia_pages(cleaned_query)
    except (HTTPError, URLError, OSError, TimeoutError, ValueError, json.JSONDecodeError):
        article_pages = []
    # The article was matched to the query, so its pictures need not repeat its words.
    image = _first_usable(cleaned_query, article_pages, check_title=False)
    if image is not None:
        return image
    # Commons full-text search is dominated by scanned PDFs, so only pictures
    # and drawings are searched. Words such as "diagram" must also appear in the
    # file page, which hides good photos, so a search without them follows.
    core = ' '.join(word for word in cleaned_query.split() if word.casefold() not in _STOP_WORDS)
    searches = [cleaned_query]
    if core and core.casefold() != cleaned_query.casefold():
        searches.append(core)
    else:
        searches.append(cleaned_query + ' diagram')
    for search_query in searches:
        search_query += ' ' + PICTURE_FILTER
        try:
            pages = _query_pages(search_query)
        except (HTTPError, URLError, OSError, TimeoutError, ValueError, json.JSONDecodeError):
            return None
        image = _first_usable(cleaned_query, pages)
        if image is not None:
            return image
    return None


_LANGUAGE_CODES = r'(?:vi|fr|de|es|pt|ru|zh|ar|ja|ko|it|nl|pl|ca|id|tr|uk|fa|he|hu|cs|sv)'


def _foreign_labels(title):
    """Commons marks translated diagrams with a language code: "Cell-fr.png", "Cell es.svg"."""
    lowered = title.casefold()
    stem = lowered.rsplit('.', 1)[0]
    return bool(re.search(r'[-_]' + _LANGUAGE_CODES + r'(?:[._-]|$)', lowered)
                or re.search(r'[ (]' + _LANGUAGE_CODES + r'\)?$', stem))


def is_document_scan(title, mime):
    return mime not in PICTURE_MIMES or bool(_DOCUMENT_TITLE_RE.search(title)) or len(title.split()) > 14


def _first_usable(cleaned_query, pages, check_title=True):
    downloads = 0
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get('title'), str) or not page['title'].startswith('File:'):
            continue
        title = page['title'][5:]
        if check_title and not _relevant(cleaned_query, title):
            continue
        if _foreign_labels(title):
            continue
        infos = page.get('imageinfo') or []
        if not isinstance(infos, list) or not infos or not isinstance(infos[0], dict):
            continue
        info = infos[0]
        width, height = info.get('width'), info.get('height')
        if isinstance(width, int) and isinstance(height, int) and min(width, height) < MIN_SIDE:
            continue          # icons and badges, not illustrations
        if is_document_scan(title.rsplit('.', 1)[0].replace('_', ' '), info.get('mime')):
            continue
        metadata = info.get('extmetadata') or {}
        license_details = _license_details(metadata)
        if not license_details:
            continue
        license_name, license_url = license_details
        artist = _metadata_value(metadata, 'Artist')
        if not artist and license_name.casefold() not in {'cc0', 'cc0 1.0', 'public domain', 'pd'}:
            continue
        thumbnail_url = info.get('thumburl')
        if isinstance(thumbnail_url, str):
            # Commons may add tracking parameters to thumburl. Never forward
            # query parameters to the media host.
            parts = urlsplit(thumbnail_url)
            thumbnail_url = urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))
        if not _allowed_media_url(thumbnail_url):
            continue
        source_url = info.get('descriptionurl')
        if not isinstance(source_url, str) or not source_url.startswith('https://commons.wikimedia.org/wiki/File:'):
            source_url = 'https://commons.wikimedia.org/wiki/' + quote(page['title'].replace(' ', '_'), safe=':')
        if downloads >= MAX_IMAGE_DOWNLOADS:
            break
        downloads += 1
        try:
            payload, content_type = _fetch_bounded(thumbnail_url, IMAGE_MAX_BYTES)
        except (HTTPError, URLError, OSError, TimeoutError, ValueError):
            continue
        if not _valid_image(payload, content_type):
            continue
        return DiagramImage(
            image_bytes=payload,
            title=_plain_text(title.rsplit('.', 1)[0].replace('_', ' '), 100),
            attribution=artist or 'Wikimedia Commons contributor',
            license=license_name,
            license_url=license_url,
            source_url=source_url,
            description=_metadata_value(metadata, 'ImageDescription')[:300],
        )
    return None
