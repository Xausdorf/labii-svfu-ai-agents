// Backslash pairs, code spans and formulas are read in source order. Markdown
// emphasis then treats their contents as opaque, including TeX subscripts.
const code = /(?<!`)(?<ticks>`+)(?!`)(?<code>[\s\S]+?)(?<!`)\k<ticks>(?!`)/;
const escape = /\\[\\$]/;
const parentheses = /\\\((?<paren>(?:\\(?!\()[^\n]|[^\\`\n])+?)\\\)/;
const brackets = /\\\[(?<bracket>(?:\\(?!\[)[\s\S]|[^\\`])+?)\\\]/;
const doubleDollar = /(?<!\$)\$\$(?!\$)(?<block>(?:\\[\s\S]|[^\\$`])+?)\$\$(?!\$)/;
const dollar = /(?<!\$)\$(?![\s$])(?<single>(?:\\[^\n]|[^\\$`\n])+?)(?<!\s)\$(?![\d$])/;
// Mixed price notation such as "$12.50 и 20$" also has two valid dollar
// boundaries. A pair of amounts joined by prose is kept as written.
const prices = /^\d+(?:[.,]\d+)?[\s,;]+(?:\p{L}+[\s,;]+)+\d+(?:[.,]\d+)?$/u;
const tokenPattern = new RegExp([escape, code, parentheses, brackets, doubleDollar, dollar].map(pattern => pattern.source).join("|"), "gu");

export function inlineTokens(text) {
  const tokens = [];
  for (const match of text.matchAll(tokenPattern)) {
    const { paren, bracket, block, single, code } = match.groups;
    const tex = paren ?? bracket ?? block ?? single;
    const raw = match[0];
    const token = { start: match.index, end: match.index + raw.length, raw };
    if (tex !== undefined && tex.trim() && !(single && prices.test(single))) {
      tokens.push({ ...token, kind: "math", tex, display: bracket !== undefined || block !== undefined });
    } else if (code !== undefined) {
      tokens.push({ ...token, kind: "code", value: code });
    } else {
      tokens.push({ ...token, kind: "text", value: raw === "\\$" ? "$" : raw });
    }
  }
  return tokens;
}

const displays = new RegExp([escape.source, code.source, /\\\[|\\\]|(?<!\$)\$\$(?!\$)/.source].join("|"), "gu");

// A closed display can span blank lines and lines that look like list items.
// An unmatched opener must not absorb the following Markdown blocks.
export function throughDisplay(lines, start, isCodeStart) {
  let close = "";
  for (let index = start; index < lines.length; index++) {
    if (index > start && isCodeStart(lines[index])) return start;
    for (const match of lines[index].matchAll(displays)) {
      const marker = match[0];
      if (close && marker === close) close = "";
      else if (marker === "\\[" && close === "\\]") return start;
      else if (!close && (marker === "$$" || marker === "\\[")) close = marker === "$$" ? "$$" : "\\]";
    }
    if (!close) return index;
  }
  return start;
}
