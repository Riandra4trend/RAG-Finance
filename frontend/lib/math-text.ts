/*
 * Models sometimes write calculations as LaTeX ("$5% \times \text{Rp60.000.000} = \mathbf{Rp3.000.000}$").
 * The chat does not typeset math, and in LaTeX "%" would even start a comment, so math segments are
 * turned into readable text ("5% × Rp60.000.000 = **Rp3.000.000**"). Code is left alone, and a lone
 * dollar sign ("US$100") is only touched when the segment really holds LaTeX commands.
 */

const SYMBOLS: Record<string, string> = {
  times: "×",
  cdot: "·",
  div: "÷",
  le: "≤",
  leq: "≤",
  ge: "≥",
  geq: "≥",
  ne: "≠",
  neq: "≠",
  approx: "≈",
  pm: "±",
  to: "→",
  rightarrow: "→",
  Rightarrow: "⇒",
  ldots: "…",
  cdots: "…",
  dots: "…",
  quad: " ",
  qquad: " ",
  left: "",
  right: "",
  displaystyle: "",
  ",": " ",
  ";": " ",
  ":": " ",
  "!": "",
  " ": " ",
};
const BOLD = /\\(?:mathbf|textbf|boldsymbol|bm)\s*\{([^{}]*)\}/g;
const PLAIN = /\\(?:text|textrm|textnormal|mathrm|mathit|textit|operatorname|mbox|hbox)\s*\{([^{}]*)\}/g;
const FRACTION = /\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g;
const COMMAND = /\\([A-Za-z]+|.)/g;
const LATEX_COMMAND = /\\(?:[A-Za-z]+|[%$,;:! ])/;
const CODE = /(```[\s\S]*?```|`[^`\n]*`)/;

/** One math segment (without its delimiters) as plain text. */
export function latexToText(math: string): string {
  let text = math;
  // Innermost groups first, so \mathbf{\text{Rp1}} and \frac{\text{a}}{b} unwind fully.
  for (let previous = ""; previous !== text; ) {
    previous = text;
    text = text
      .replace(PLAIN, "$1")
      .replace(FRACTION, "$1 / $2")
      .replace(BOLD, (_, inner: string) => (inner.trim() ? `**${inner.trim()}**` : ""));
  }
  return text
    .replace(COMMAND, (_, name: string) => SYMBOLS[name] ?? name)
    .replace(/[{}]/g, "")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

function convertProse(text: string): string {
  return text
    .replace(/\$\$([\s\S]+?)\$\$/g, (_, math: string) => latexToText(math))
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, math: string) => latexToText(math))
    .replace(/\\\(([\s\S]+?)\\\)/g, (_, math: string) => latexToText(math))
    .replace(/\$([^$\n]+?)\$/g, (segment, math: string) => (LATEX_COMMAND.test(math) ? latexToText(math) : segment));
}

/** Markdown with every LaTeX math segment outside code turned into readable text. */
export function normalizeMath(markdown: string): string {
  if (!markdown.includes("$") && !markdown.includes("\\")) return markdown;
  return markdown
    .split(CODE)
    .map((part, index) => (index % 2 === 1 ? part : convertProse(part)))
    .join("");
}
