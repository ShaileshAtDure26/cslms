/**
 * Safe Markdown subset for descriptions and comments.
 *
 * Builds React elements directly: no HTML string is ever injected, so user text cannot carry
 * script, styles, iframes or tracking pixels. Supported: paragraphs, # / ## / ### headings,
 * - / * / 1. lists, > quotes, ``` code blocks, `code`, **bold**, *italic* / _italic_,
 * [text](https://…) and bare https:// links, @Mentions, and (optionally) work-item keys.
 */
import { Fragment, type ReactNode } from "react";
import { Link } from "react-router-dom";

const SAFE_URL = /^(https?:\/\/|mailto:)/i;
const INLINE = new RegExp(
  [
    "`([^`]+)`",                                   // 1 code
    "\\*\\*([^*]+)\\*\\*",                          // 2 bold
    "\\*([^*\\s][^*]*)\\*|_([^_\\s][^_]*)_",        // 3,4 italic
    "\\[([^\\]]+)\\]\\(([^)\\s]+)\\)",              // 5,6 link
    "(https?:\\/\\/[^\\s<>()]+[^\\s<>().,;:!?'\"])", // 7 bare url
    "(@[A-Z][\\w.'-]*(?: [A-Z][\\w.'-]*)?)",       // 8 mention
    "\\b([A-Z][A-Z0-9]{1,9}-\\d{1,9})\\b",          // 9 item key
  ].join("|"),
  "g",
);

function inline(text: string, linkKeys: boolean, keyPrefix: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let n = 0;
  for (const m of text.matchAll(INLINE)) {
    const i = m.index ?? 0;
    if (i > last) out.push(text.slice(last, i));
    const k = `${keyPrefix}-${n++}`;
    if (m[1] !== undefined) out.push(<code key={k} className="mono">{m[1]}</code>);
    else if (m[2] !== undefined) out.push(<strong key={k}>{inline(m[2], linkKeys, k)}</strong>);
    else if (m[3] !== undefined || m[4] !== undefined) out.push(<em key={k}>{inline(m[3] ?? m[4], linkKeys, k)}</em>);
    else if (m[5] !== undefined) {
      out.push(SAFE_URL.test(m[6])
        ? <a key={k} href={m[6]} target="_blank" rel="noopener noreferrer nofollow">{m[5]}</a>
        : m[0]);
    } else if (m[7] !== undefined) out.push(<a key={k} href={m[7]} target="_blank" rel="noopener noreferrer nofollow">{m[7]}</a>);
    else if (m[8] !== undefined) out.push(<span key={k} className="mention">{m[8]}</span>);
    else if (m[9] !== undefined) out.push(linkKeys ? <Link key={k} to={`/tickets/${m[9]}`} className="mono">{m[9]}</Link> : m[9]);
    last = i + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

type Block =
  | { kind: "p" | "quote"; lines: string[] }
  | { kind: "h"; level: 1 | 2 | 3; text: string }
  | { kind: "ul" | "ol"; items: string[] }
  | { kind: "code"; text: string };

function parse(src: string): Block[] {
  const lines = src.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim() === "") { i++; continue; }
    if (line.startsWith("```")) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      i++;
      blocks.push({ kind: "code", text: body.join("\n") });
      continue;
    }
    const h = /^(#{1,3})\s+(.*)$/.exec(line);
    if (h) { blocks.push({ kind: "h", level: h[1].length as 1 | 2 | 3, text: h[2] }); i++; continue; }
    const list = (re: RegExp, kind: "ul" | "ol") => {
      const items: string[] = [];
      while (i < lines.length && re.test(lines[i])) items.push(lines[i++].replace(re, ""));
      blocks.push({ kind, items });
    };
    if (/^\s*[-*]\s+/.test(line)) { list(/^\s*[-*]\s+/, "ul"); continue; }
    if (/^\s*\d+[.)]\s+/.test(line)) { list(/^\s*\d+[.)]\s+/, "ol"); continue; }
    const kind = line.startsWith(">") ? "quote" : "p";
    const body: string[] = [];
    while (i < lines.length && lines[i].trim() !== "" && !lines[i].startsWith("```") &&
           !/^(#{1,3})\s/.test(lines[i]) && !/^\s*([-*]|\d+[.)])\s+/.test(lines[i]) &&
           (kind === "quote") === lines[i].startsWith(">")) {
      body.push(kind === "quote" ? lines[i].replace(/^>\s?/, "") : lines[i]);
      i++;
    }
    blocks.push({ kind, lines: body });
  }
  return blocks;
}

export function Markdown({ text, linkKeys = false, className = "" }: { text: string; linkKeys?: boolean; className?: string }) {
  if (!text.trim()) return null;
  return (
    <div className={`md ${className}`}>
      {parse(text).map((b, bi) => {
        const k = `b${bi}`;
        const lines = (ls: string[]) => ls.map((l, li) => (
          <Fragment key={li}>{li > 0 && <br />}{inline(l, linkKeys, `${k}-${li}`)}</Fragment>));
        switch (b.kind) {
          case "code": return <pre key={k} className="md-code"><code>{b.text}</code></pre>;
          case "h": { const H = (`h${b.level + 2}`) as "h3" | "h4" | "h5"; return <H key={k}>{inline(b.text, linkKeys, k)}</H>; }
          case "ul": return <ul key={k}>{b.items.map((it, j) => <li key={j}>{inline(it, linkKeys, `${k}-${j}`)}</li>)}</ul>;
          case "ol": return <ol key={k}>{b.items.map((it, j) => <li key={j}>{inline(it, linkKeys, `${k}-${j}`)}</li>)}</ol>;
          case "quote": return <blockquote key={k}>{lines(b.lines)}</blockquote>;
          default: return <p key={k}>{lines(b.lines)}</p>;
        }
      })}
    </div>
  );
}
