"""Turn current-turn course search evidence into application-owned chat links."""

import re
from collections import Counter
from posixpath import normpath
from urllib.parse import parse_qs, unquote, urlsplit

from .presentation import material_url


# Match the reply renderer's fenced code, implicit SQL, and inline literals.
_LIST_ITEM = r"([-+*•]|\d{1,6}[.)])[ \t]+"
_BLOCK_PREFIX = rf"[ \t]*(?:(?:>[ \t]*|{_LIST_ITEM}))*"
_FENCE_OPEN = rf"^(?P<prefix>{_BLOCK_PREFIX})(?P<fence>`{{3,}}|~{{3,}})[ \t]*[^\s`~]*[ \t]*\r?$"
_QUOTE = re.compile(r"^ {0,3}> ?")
_ITEM = re.compile(rf"^( *){_LIST_ITEM}")
_SQL_START = (
    r"(?ai:SELECT(?:[ \t]+[\w*(\"'@`\[]|[ \t]*\r?$)|WITH[ \t]+\w+[ \t]+AS[ \t]*\("
    r"|INSERT[ \t]+INTO\b|UPDATE[ \t]+\w+[ \t]+SET\b|DELETE[ \t]+FROM\b|CREATE[ \t]+(?:TABLE|VIEW)\b)"
)
_TABLE_START = re.compile(
    r"[^\n]*\|[^\n]*\n[ \t]*(?=[^\n]*\|)\|?[ \t]*:?-+:?(?:[ \t]*\|[ \t]*:?-+:?)*[ \t]*\|?[ \t]*\r?$",
    re.MULTILINE,
)
_BLOCK_START = rf"[ \t]*(?:\r?$|#{{1,6}}[ \t]+|>|`{{3,}}|~{{3,}}|-{{3,}}[ \t]*\r?$|{_LIST_ITEM})"
_BLOCK_BOUNDARY = re.compile(_BLOCK_START, re.MULTILINE)
_SQL_BODY = re.compile(rf"(?:(?![^\n]*;[ \t]*\r?$)[^\n]*\n(?!(?:{_BLOCK_START}|{_TABLE_START.pattern})))*[^\n]*",
                       re.MULTILINE)
_SQL_CODE = rf"(?P<sql>^{_BLOCK_PREFIX}(?={_SQL_START}){_SQL_BODY.pattern})"
_INLINE_LITERALS = (
    r"\\[\\$]",
    rf"(?<!`)(?P<ticks>`+)(?!`)(?:(?!\r?\n{_BLOCK_START})[\s\S])+?(?<!`)(?P=ticks)(?!`)",
    r"\\\((?:\\(?!\()[^\n]|[^\\`\n])+?\\\)",
    r"\\\[(?:\\(?!\[)[\s\S]|[^\\`])+?\\\]",
    r"(?<!\$)\$\$(?!\$)(?:\\[\s\S]|[^\\$`])+?\$\$(?!\$)",
    r"(?<!\$)\$(?![\s$])(?:\\[^\n]|[^\\$`\n])+?(?<!\s)\$(?![\d$])",
)
_INLINE = re.compile("|".join(_INLINE_LITERALS), re.MULTILINE)
_OPAQUE = re.compile("|".join((_FENCE_OPEN, _SQL_CODE, *_INLINE_LITERALS)), re.MULTILINE)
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
        hostname = unquote(url.hostname or "").casefold()
        if hostname.rstrip(".") == _FIXTURE_HOST:
            return unquote(url.path[1:] + ("#" + url.fragment if url.fragment else ""))
        if url.scheme:
            normalized_port = _port(url)
            origin_port = _port(origin)
            if (url.scheme, hostname, normalized_port) != (origin.scheme, origin.hostname, origin_port):
                return None
        path = re.sub(r"%2e", ".", url.path, flags=re.IGNORECASE)
        if normpath(path) == _MATERIAL_PATH and not path.endswith("/"):
            ids = parse_qs(url.query, keep_blank_values=True).get("source", [])
            return ids[0] if len(ids) == 1 else ""
    except ValueError:
        # The browser also leaves malformed destinations as literal text.
        pass
    return None


def _containers(prefix):
    containers = []
    while prefix.strip():
        quote = _QUOTE.match(prefix)
        if quote:
            containers.append(None)
            prefix = prefix[quote.end():]
            continue
        item = _ITEM.match(prefix)
        if item is None:
            return None
        containers.append((len(item[1]), item.end()))
        prefix = prefix[item.end():]
    return containers


def _container_line(line, containers):
    for container in containers:
        if container is None:
            prefix = _QUOTE.match(line)
            if prefix is None:
                return None
            line = line[prefix.end():]
        elif line.strip():
            indent, first_content = container
            leading = len(line) - len(line.lstrip())
            if leading <= indent:
                return None
            line = line[min(leading, first_content):]
    return line


def _fence_containers(text, opening):
    prefix = opening["prefix"]
    containers = _containers(prefix)
    if containers is None or any(item is not None for item in containers):
        return containers
    indent = len(_container_line(prefix, containers))
    if not indent:
        return containers
    # A list item can introduce a fence on a later, indented line.
    for previous in reversed(text[:opening.start()].split("\n")):
        line = _container_line(previous, containers)
        if line is None:
            break
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            item = _ITEM.match(line)
            if item:
                containers.append((len(item[1]), item.end()))
            break
    return containers


def _fence_end(text, opening, containers):
    fence = opening["fence"]
    lines = re.compile(r"[^\n]*\n|[^\n]+$").finditer(text, opening.end() + 1)
    for line in lines:
        content = _container_line(line[0].rstrip("\r\n"), containers)
        if content is None:
            return line.start(), False
        closing = content.strip()
        if closing.startswith(fence) and not closing.strip(fence[0]):
            return line.end(), False
    return len(text), not containers


def _table_columns(line):
    visible = _INLINE.sub("\x00", line.strip())
    pipes = [match.start() for match in re.finditer(r"\\.|\|", visible) if match[0] == "|"]
    return len(pipes) + 1 - (pipes[0] == 0) - (pipes[-1] == len(visible) - 1) if pipes else 0


def _sql_end(text, end):
    while end < len(text) and not text[text.rfind("\n", 0, end) + 1:end].rstrip().endswith(";"):
        start = end + 1
        table = _TABLE_START.match(text, start)
        if table is None or _BLOCK_BOUNDARY.match(text, start):
            break
        heading, divider = table[0].split("\n")
        if heading.strip("| \t\r") and _table_columns(heading) == _table_columns(divider):
            break
        # SQL can contain pipe characters. A malformed table stays inside the SQL block.
        end = _SQL_BODY.match(text, start).end()
    return end


def _mask_literals(answer):
    """Keep the renderer's literal code/math out of links while retaining offsets."""
    normalized = re.sub(r"\r(?!\n)", "\n", answer)
    fragments = []
    end = 0
    unclosed = None
    while match := _OPAQUE.search(normalized, end):
        start = match.start()
        fragments.append(normalized[end:start])
        end = match.end()
        if match["fence"]:
            containers = _fence_containers(normalized, match)
            if containers is None:
                fragments.append(match[0])
                continue
            end, extends_reply = _fence_end(normalized, match, containers)
            if extends_reply:
                unclosed = start
        elif match["sql"]:
            end = _sql_end(normalized, end)
        # Replace literals without moving offsets or accidentally joining paragraphs.
        fragments.append(re.sub(r"[^\r\n]", "\x00", normalized[start:end]))
    fragments.append(normalized[end:])
    return "".join(fragments), unclosed


def reply_link_targets(answer):
    """Yield Markdown link destinations outside code and formulas."""
    masked, _ = _mask_literals(answer)
    yield from (link[2] for link in _LINK.finditer(masked) if not link[2].startswith("<") and "\x00" not in link[2])


def _contains(text, phrase):
    return bool(phrase and re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text))


def _normalized(text):
    return " ".join(text.casefold().split())


def _citation_label(item):
    label = " ".join(f"{item['document']}, {item['section']}".split())
    return label if not re.search(r"[\[\]`$\\]", label) else "Открыть материал"


def material_citation(item):
    return f"[{_citation_label(item)}]({material_url('', item['source_id'])})"


def _scan_reply(answer, origin):
    masked, unclosed = _mask_literals(answer)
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
    return "".join(fragments), cited_ids, masked, prose, unclosed


def render_source_links(answer, sources, *, origin=""):
    """Link only retrieved IDs or sources identified by title and section in prose."""
    origin = urlsplit(origin)
    stripped, cited_ids, masked, matches, unclosed = _scan_reply(answer, origin)
    while stripped != answer:
        # Removing a destination can expose a nested link. Its address was hidden in the original reply.
        answer = stripped
        stripped, _, masked, matches, unclosed = _scan_reply(answer, origin)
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
            links[source_id] = "- " + material_citation(item)
    if not links:
        return answer
    links = "\n".join(links.values())
    # An unfinished fence consumes everything after it in the reply renderer.
    if unclosed is not None:
        return f"{answer[:unclosed]}\n{links}\n\n{answer[unclosed:]}"
    return f"{answer}\n\n{links}"
