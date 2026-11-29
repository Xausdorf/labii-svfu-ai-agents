import { h } from "vue";
import { inlineTokens } from "./math-format.js";

function cellsOf(line) {
  if (!line?.includes("|")) return null;
  const raw = line.trim();
  const spans = inlineTokens(raw).filter(token => token.kind === "code" || token.kind === "math");
  const cells = [];
  let spanIndex = 0, start = 0;
  let text = "", leading = false, trailing = false;
  for (const match of raw.matchAll(/\\.|\|/gu)) {
    const marker = match[0], index = match.index;
    if (marker !== "|" && marker !== "\\|") continue;
    while (spans[spanIndex]?.end <= index) spanIndex++;
    const span = spans[spanIndex];
    const kind = span?.start <= index ? span.kind : null;
    if (marker === "\\|") {
      // In TeX this is a norm symbol. In Markdown cells it encodes a literal pipe.
      if (kind === "math") continue;
      text += raw.slice(start, index) + "|";
    } else {
      if (kind) continue;
      if (index === 0) leading = true;
      if (index === raw.length - 1) trailing = true;
      cells.push((text + raw.slice(start, index)).trim());
      text = "";
    }
    start = index + marker.length;
  }
  if (!cells.length) return null;
  cells.push((text + raw.slice(start)).trim());
  if (leading) cells.shift();
  if (trailing) cells.pop();
  return cells;
}

function tableHeader(lines, start) {
  const separator = lines[start + 1];
  if (!separator || !/^[\s:|\-]+$/u.test(separator)) return null;
  const markers = cellsOf(separator);
  if (!markers || !markers.every(marker => /^:?-+:?$/.test(marker))) return null;
  const headings = cellsOf(lines[start]);
  if (!headings || headings.length !== markers.length || !headings.some(Boolean)) return null;
  return { headings, markers };
}

export function startsReplyTable(lines, start) {
  return tableHeader(lines, start) !== null;
}

export function readReplyTable(lines, start, renderInline) {
  const header = tableHeader(lines, start);
  if (!header) return null;
  const alignments = header.markers.map(marker => {
    if (marker.startsWith(":")) return marker.endsWith(":") ? "center" : "left";
    return marker.endsWith(":") ? "right" : null;
  });
  function row(tag, cells) {
    return h("tr", cells.map((cell, i) => h(tag, {
      scope: tag === "th" ? "col" : undefined,
      style: alignments[i] ? { textAlign: alignments[i] } : undefined,
    }, renderInline(cell))));
  }
  const thead = h("thead", [row("th", header.headings)]);
  const rows = [];
  let next = start + 2;
  for (; next < lines.length; next++) {
    const cells = cellsOf(lines[next]);
    if (!cells || cells.length !== header.headings.length) break;
    rows.push(row("td", cells));
  }
  const table = h("table", [thead, h("tbody", rows)]);
  return { node: h("div", { class: "reply-table", role: "region", "aria-label": "Таблица ответа", tabindex: 0 }, [table]), next };
}
