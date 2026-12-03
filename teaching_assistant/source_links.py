"""Turn current-turn course search evidence into application-owned chat links."""

import re
from collections import Counter
from posixpath import normpath
from urllib.parse import parse_qs, unquote, urlsplit

from .presentation import material_url


# Match the reply renderer's fenced code, implicit SQL, and inline literals.
_BLOCK_PREFIX = r"[ \t]*(?:(?:>[ \t]*|(?:[-+*•]|\d{1,6}[.)])[ \t]+))*"
_FENCED_CODE = (
    rf"^{_BLOCK_PREFIX}(?P<fence>(?P<mark>`|~)(?P=mark){{2,}})[ \t]*[^\s`~]*[ \t]*\r?$"
    rf"(?:(?:\n|\Z)(?s:.*?)^{_BLOCK_PREFIX}(?P=fence)(?P=mark)*[ \t]*\r?$|(?P<unclosed>(?s:.*)\Z))"
)
_SQL_START = (
    r"(?ai:SELECT(?:[ \t]+[\w*(\"'@`\[]|[ \t]*\r?$)|WITH[ \t]+\w+[ \t]+AS[ \t]*\("
    r"|INSERT[ \t]+INTO\b|UPDATE[ \t]+\w+[ \t]+SET\b|DELETE[ \t]+FROM\b|CREATE[ \t]+(?:TABLE|VIEW)\b)"
)
_BLOCK_START = r"[ \t]*(?:\r?$|#{1,6}[ \t]+|>|`{3,}|~{3,}|-{3,}[ \t]*\r?$|[-+*•][ \t]+|\d+[.)][ \t]+|\|)"
_SQL_CODE = rf"^{_BLOCK_PREFIX}(?={_SQL_START})(?:(?![^\n]*;[ \t]*\r?$)[^\n]*\n(?!{_BLOCK_START}))*[^\n]*"
_INLINE_LITERALS = (
    r"\\[\\$]",
    r"(?<!`)(?P<ticks>`+)(?!`)[\s\S]+?(?<!`)(?P=ticks)(?!`)",
    r"\\\((?:\\(?!\()[^\n]|[^\\`\n])+?\\\)",
    r"\\\[(?:\\(?!\[)[\s\S]|[^\\`])+?\\\]",
    r"(?<!\$)\$\$(?!\$)(?:\\[\s\S]|[^\\$`])+?\$\$(?!\$)",
    r"(?<!\$)\$(?![\s$])(?:\\[^\n]|[^\\$`\n])+?(?<!\s)\$(?![\d$])",
)
_OPAQUE = re.compile("|".join((_FENCED_CODE, _SQL_CODE, *_INLINE_LITERALS)), re.MULTILINE)
_LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)")
_BARE_URL = re.compile(r"(?:https?://|/api/materials\?)[^\s<>]+", re.IGNORECASE)
_MATERIAL_PATH = urlsplit(material_url("", "")).path
_FIXTURE_HOST = "materials.example.invalid"


def _port(url):
    port = url.port
    return port if port is not None else (443 if url.scheme == "https" else 80)


def _link_source(href, origin):
    """Return None for unrelated links, or the claimed ID for a material link."""
    if href.startswith("<") and href.endswith(">"):
        href = href[1:-1]
    if not re.match(r"(?:https?://|/(?!/))", href, re.IGNORECASE) or re.search(r"[\\\x00-\x1f\x7f]", href):
        return None
    try:
        url = urlsplit(re.sub(r"^(https?:)/{2,}", r"\1//", href, flags=re.IGNORECASE))
        if url.hostname and url.hostname.rstrip(".") == _FIXTURE_HOST:
            return unquote(url.path[1:] + ("#" + url.fragment if url.fragment else ""))
        if url.scheme:
            normalized_port = _port(url)
            origin_port = _port(origin)
            if (url.scheme, url.hostname, normalized_port) != (origin.scheme, origin.hostname, origin_port):
                return None
        path = re.sub(r"%2e", ".", url.path, flags=re.IGNORECASE)
        if normpath(path) == _MATERIAL_PATH and not path.endswith("/"):
            ids = parse_qs(url.query, keep_blank_values=True).get("source", [])
            return ids[0] if len(ids) == 1 else ""
    except ValueError:
        # The browser also leaves malformed destinations as literal text.
        pass
    return None


def _visible(text):
    # Replace literals without moving offsets or accidentally joining paragraphs.
    return re.sub(r"[^\r\n]", "\x00", text)


def _contains(text, phrase):
    return bool(phrase and re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text))


def _normalized(text):
    return " ".join(text.casefold().split())


def _citation_label(item):
    label = " ".join(f"{item['document']}, {item['section']}".split())
    return label if not re.search(r"[\[\]`$\\]", label) else "Открыть материал"


def _scan_reply(answer, origin):
    # Keep offsets into the original answer even for legacy CR-only line breaks.
    normalized = re.sub(r"\r(?!\n)", "\n", answer)
    masked = _OPAQUE.sub(lambda match: _visible(match[0]), normalized)
    fragments, prose, cited_ids = [], [], set()
    end = 0
    for link in _LINK.finditer(masked):
        start, label_end = link.span(1)
        claimed = _link_source(link[2], origin)
        if claimed is not None:
            cited_ids.add(claimed)
            fragments.extend((answer[end:link.start()], answer[start:label_end]))
            end = link.end()
        prose.append(link)
    fragments.append(answer[end:])
    return "".join(fragments), cited_ids, masked, prose


def render_source_links(answer, sources, *, origin=""):
    """Link only retrieved IDs or sources identified by title and section in prose."""
    origin = urlsplit(origin)
    stripped, cited_ids, masked, matches = _scan_reply(answer, origin)
    while stripped != answer:
        # Removing a destination can expose a nested link. Its address was hidden in the original reply.
        answer = stripped
        stripped, _, masked, matches = _scan_reply(answer, origin)
    prose = []
    end = 0
    for link in matches:
        prose.extend((masked[end:link.start()], link[1]))
        end = link.end()
    prose.append(masked[end:])
    visible = _BARE_URL.sub(" ", " ".join(prose)).replace("\x00", " ")
    paragraphs = [_normalized(block) for block in re.split(r"\n[ \t]*\r?\n", visible)]
    titles = Counter((_normalized(item["document"]), _normalized(item["section"])) for item in sources)
    links = {}
    for item in sources:
        source_id = item["source_id"]
        title = _normalized(item["document"]), _normalized(item["section"])
        id_mentioned = re.search(r"(?<![\w/#-])" + re.escape(source_id) + r"(?![\w/#-]|\.\w)", visible)
        if source_id in cited_ids or id_mentioned or (titles[title] == 1 and any(
                all(_contains(paragraph, name) for name in title) for paragraph in paragraphs)):
            links[source_id] = f"- [{_citation_label(item)}]({material_url('', source_id)})"
    if not links:
        return answer
    links = "\n".join(links.values())
    # An unfinished fence consumes everything after it in the reply renderer.
    for literal in _OPAQUE.finditer(answer):
        if literal["unclosed"] is not None:
            start = literal.start()
            return f"{answer[:start]}\n{links}\n\n{answer[start:]}"
    return f"{answer}\n\n{links}"
