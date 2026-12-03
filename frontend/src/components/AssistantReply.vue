<script>
import { defineAsyncComponent, h } from "vue";
import { renderReply } from "./reply-format.js";

const literal = ({ raw }) => h("span", { class: "math-source" }, raw);
const MathFormula = defineAsyncComponent({
  loader: () => import("./MathFormula.vue").catch(() => literal),
  loadingComponent: literal,
  delay: 0,
});
const math = ({ tex, display, raw }) => h(MathFormula, { source: tex, display, raw });

export default {
  props: { text: { type: String, required: true }, firstHeadingLevel: { type: Number, default: 2 } },
  render() {
    return h("div", { class: "message-body formatted-reply" }, renderReply(this.text, { math, firstHeadingLevel: this.firstHeadingLevel }));
  },
};
</script>

<style>
.formatted-reply {
  min-width: 0; white-space: normal; line-height: 1.62;
  --reply-rule: color-mix(in srgb, var(--stroke) 40%, transparent);
}
.formatted-reply :where(p, h2, h3, h4, h5, h6, ul, ol, pre, hr, blockquote) { margin: 0; }
.formatted-reply > * + * { margin-block-start: .85em; }
.formatted-reply :is(h2, h3, h4, h5, h6) {
  color: var(--ink); font-weight: 620; line-height: 1.24; letter-spacing: -.018em; text-wrap: balance;
}
.formatted-reply h2 { font-size: 1.4em; }
.formatted-reply h3 { font-size: 1.19em; }
.formatted-reply :is(h4, h5, h6) { font-size: 1.04em; }
.formatted-reply > * + :is(h2, h3, h4, h5, h6) { margin-block-start: 1.35em; }
.formatted-reply > :is(h2, h3, h4, h5, h6) + * { margin-block-start: .4em; }
.formatted-reply p { white-space: pre-line; text-wrap: pretty; }
.formatted-reply strong { font-weight: 650; }
.formatted-reply a { color: var(--ink); text-decoration: underline; text-underline-offset: .18em; }
.formatted-reply a:hover { text-decoration-thickness: 2px; }
.formatted-reply blockquote { border-inline-start: 3px solid var(--stroke); padding-inline-start: 1em; }
.formatted-reply blockquote > * + * { margin-block-start: .6em; }
.formatted-reply :is(ol, ul) { padding-inline-start: 1.55em; }
.formatted-reply li { padding-inline-start: .18em; }
.formatted-reply li::marker { color: var(--secondary); font-weight: 580; font-variant-numeric: tabular-nums; }
.formatted-reply li + li, .formatted-reply li > * + * { margin-block-start: .38em; }
.formatted-reply hr { border: 0; border-top: 1px solid var(--reply-rule); margin-block: 1.25em; }
.formatted-reply code, .math-source { font: .86em/1.55 Consolas, "Liberation Mono", monospace; }
.formatted-reply :not(pre) > code { padding: .07em .32em; border-radius: .28rem; background: var(--user-fill); }
.formatted-reply pre {
  max-width: 100%; overflow-x: auto; padding: .9em 1.08em; border: 1px solid var(--reply-rule);
  border-radius: .8rem; background: color-mix(in srgb, var(--surface) 70%, var(--user-fill));
  white-space: pre; overflow-wrap: normal; tab-size: 4; line-height: 1.45;
}
.formatted-reply pre[data-language]::before {
  content: attr(data-language); display: block; margin-bottom: .5rem;
  font: 600 .78rem/1.4 var(--font-sans); color: var(--secondary);
}
.reply-table { max-width: 100%; overflow-x: auto; overflow-wrap: normal; word-break: normal; overscroll-behavior-x: contain; }
.reply-table table { width: 100%; border-collapse: collapse; font-size: .96em; line-height: 1.45; font-variant-numeric: tabular-nums; }
.reply-table :is(th, td) { padding: .55em .8em; border-bottom: 1px solid var(--reply-rule); text-align: start; vertical-align: top; }
.reply-table th { background: var(--user-fill); font-weight: 620; }
@media (max-width: 37.5rem) {
  .formatted-reply h2 { font-size: 1.27em; }
  .reply-table :is(th, td) { padding: .48em .6em; }
}
</style>
