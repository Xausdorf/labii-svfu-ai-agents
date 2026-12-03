import { h } from "vue";
import { inlineTokens, throughDisplay } from "./math-format.js";
import { readReplyTable, startsReplyTable } from "./reply-table.js";

const fence = /^\s*(`{3,}|~{3,})(?:\s*([^\s`~]+))?\s*$/;
const divider = /^\s{0,3}-{3,}\s*$/;
const heading = /^\s{0,3}(#{1,6})\s+(.+)$/;
const quote = /^ {0,3}> ?(.*)$/;
const item = /^( *)([-+*•]|\d{1,6}[.)])[ \t]+(.+)$/;
const sql = /^\s*(?:SELECT(?:\s+[\w*("'@`\[]|\s*$)|WITH\s+\w+\s+AS\s*\(|INSERT\s+INTO\b|UPDATE\s+\w+\s+SET\b|DELETE\s+FROM\b|CREATE\s+(?:TABLE|VIEW)\b)/i;
const ordered = marker => /^\d/.test(marker);

function emphasis(text, literal, depth = 0) {
  if (depth > 4) return literal(text);
  const pattern = /\*\*(?=\S)(.+?)\*\*|(?<![\p{L}\p{N}_])__(?=\S)(.+?)__(?![\p{L}\p{N}_])|\*(?!\*|\s)([^*\n]+?)\*|(?<![\p{L}\p{N}_])_(?!_|\s)([^_\n]+?)_(?![\p{L}\p{N}_])/gu;
  const parts = [];
  let end = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > end) parts.push(...literal(text.slice(end, match.index)));
    const strong = match[1] ?? match[2];
    parts.push(h(strong ? "strong" : "em", emphasis(strong ?? match[3] ?? match[4], literal, depth + 1)));
    end = match.index + match[0].length;
  }
  if (end < text.length) parts.push(...literal(text.slice(end)));
  return parts;
}

function emitToken(token, math) {
  if (token.kind === "text") return token.value;
  if (token.kind === "code") return h("code", token.value);
  const { tex, display, raw } = token;
  if (!math) return raw;
  try { return math({ tex, display, raw }) ?? raw; }
  catch { return raw; }
}

function inline(text, math, tokens = inlineTokens(text)) {
  // Keep emphasis around code/math working without interpreting their contents.
  // The marker is absent from the actual reply, including pasted Unicode text.
  let marker = "\uFFFC";
  while (text.includes(marker)) marker += "\uFFFD";
  let masked = "", end = 0;
  for (const [index, token] of tokens.entries()) {
    masked += text.slice(end, token.start) + marker + index + ";";
    end = token.end;
  }
  masked += text.slice(end);
  const holes = new RegExp(marker + "(\\d+);", "g");
  const nodes = tokens.map(token => emitToken(token, math));
  const literal = value => value.split(holes).map((part, i) => i % 2 ? nodes[Number(part)] : part);
  const links = /(?<!!)\[([^\]\n]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)/gu;
  masked = masked.replace(links, (raw, label, href) => {
    if (href.includes(marker) || /[\\\u0000-\u001f\u007f]/u.test(href)
      || !/^(?:https?:\/\/|\/(?!\/))/iu.test(href)) return raw;
    try { new URL(href, "https://localhost"); } catch { return raw; }
    nodes.push(h("a", { href, target: "_blank", rel: "noopener noreferrer" }, emphasis(label, literal)));
    return marker + (nodes.length - 1) + ";";
  });
  return emphasis(masked, literal);
}

function paragraphs(text, math) {
  const tokens = inlineTokens(text);
  if (!tokens.some(token => token.display)) return [h("p", inline(text, math, tokens))];
  const nodes = [];
  let start = 0;
  for (const token of tokens) {
    if (token.kind !== "math" || !token.display) continue;
    const lineStart = text.lastIndexOf("\n", token.start - 1) + 1;
    const newline = text.indexOf("\n", token.end);
    const lineEnd = newline < 0 ? text.length : newline;
    if (text.slice(lineStart, token.start).trim() || text.slice(token.end, lineEnd).trim()) continue;
    if (lineStart > start) nodes.push(h("p", inline(text.slice(start, lineStart - 1), math)));
    nodes.push(emitToken(token, math));
    start = lineEnd + 1;
  }
  if (start < text.length) nodes.push(h("p", inline(text.slice(start), math)));
  return nodes;
}

function readList(lines, start, depth, math, headings) {
  const first = lines[start].match(item);
  const indent = first[1].length;
  const numbered = ordered(first[2]);
  const items = [];
  let next = start;
  while (next < lines.length) {
    const entry = lines[next].match(item);
    if (!entry || entry[1].length !== indent || ordered(entry[2]) !== numbered) break;
    const content = [entry[3]];
    next++;
    while (next < lines.length) {
      const line = lines[next];
      if (!line.trim()) { content.push(""); next++; continue; }
      const leading = line.length - line.trimStart().length;
      if (leading <= indent) break;
      content.push(line.slice(Math.min(leading, entry[0].length - entry[3].length)));
      next++;
    }
    items.push(h("li", blocks(content, depth + 1, math, headings)));
  }
  const startNumber = numbered ? parseInt(first[2], 10) : 1;
  return { node: h(numbered ? "ol" : "ul", startNumber !== 1 ? { start: startNumber } : {}, items), next };
}

const isCodeStart = line => fence.test(line) || sql.test(line);

function blocks(lines, depth, math, headings) {
  // Overly deep model output remains readable as literal text.
  if (depth > 8) return [h("p", lines.join("\n"))];
  const nodes = [];
  let pos = 0;
  while (pos < lines.length) {
    const line = lines[pos++];
    if (!line.trim()) continue;
    const opening = line.match(fence);
    if (opening) {
      const marker = opening[1];
      const closing = new RegExp("^\\s*" + marker[0] + "{" + marker.length + ",}\\s*$");
      const start = pos;
      while (pos < lines.length && !closing.test(lines[pos])) pos++;
      nodes.push(h("pre", opening[2] ? { "data-language": opening[2] } : {}, [h("code", lines.slice(start, pos).join("\n"))]));
      if (pos < lines.length) pos++;
      continue;
    }
    const title = line.match(heading);
    if (title) {
      const rank = title[1].length;
      const { ranks, firstHeadingLevel } = headings;
      while (ranks.length && ranks.at(-1) >= rank) ranks.pop();
      ranks.push(rank);
      nodes.push(h("h" + Math.min(6, firstHeadingLevel + ranks.length - 1), inline(title[2], math)));
      continue;
    }
    const quoted = line.match(quote);
    if (quoted) {
      const content = [quoted[1]];
      while (pos < lines.length && quote.test(lines[pos])) content.push(lines[pos++].replace(quote, "$1"));
      nodes.push(h("blockquote", blocks(content, depth + 1, math, headings)));
      continue;
    }
    const table = readReplyTable(lines, pos - 1, value => inline(value, math));
    if (table) { nodes.push(table.node); pos = table.next; continue; }
    if (divider.test(line)) { nodes.push(h("hr")); continue; }
    if (item.test(line)) {
      const list = readList(lines, pos - 1, depth, math, headings);
      nodes.push(list.node);
      pos = list.next;
      continue;
    }
    if (sql.test(line)) {
      const start = pos - 1;
      while (pos < lines.length && lines[pos].trim() && !/;\s*$/.test(lines[pos - 1])
        && !fence.test(lines[pos]) && !heading.test(lines[pos]) && !item.test(lines[pos])
        && !divider.test(lines[pos]) && !quote.test(lines[pos]) && !startsReplyTable(lines, pos)) pos++;
      nodes.push(h("pre", [h("code", lines.slice(start, pos).join("\n"))]));
      continue;
    }
    const start = pos - 1;
    pos = throughDisplay(lines, start, isCodeStart) + 1;
    while (pos < lines.length && lines[pos].trim() && !isCodeStart(lines[pos])
      && !heading.test(lines[pos]) && !item.test(lines[pos]) && !quote.test(lines[pos])
      && !divider.test(lines[pos]) && !startsReplyTable(lines, pos)) {
      pos = throughDisplay(lines, pos, isCodeStart) + 1;
    }
    nodes.push(...paragraphs(lines.slice(start, pos).join("\n"), math));
  }
  return nodes;
}

export function renderReply(text, { math, firstHeadingLevel = 2 } = {}) {
  return blocks(text.replace(/\r\n?/g, "\n").split("\n"), 0, math, { ranks: [], firstHeadingLevel });
}
