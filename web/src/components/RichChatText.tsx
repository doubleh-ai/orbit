import { Fragment, useMemo, type ReactNode } from "react";
import { Copy } from "lucide-react";
import { Lexer, type Token, type Tokens } from "marked";
import { useApp } from "../ctx";

const OPTIONS = { gfm: true, breaks: true };
const TRAVEL_TOKEN = /(\b(?:(?:[A-Z]{2}|\d[A-Z])\d{1,4}|[GD]\d{2,4})\b|\b\d{1,2}:\d{2}(?:\s*[–—~-]\s*\d{1,2}:\d{2})?\b)/g;
// Accept plain-text priority headings in saved conversations as well as new Markdown.
// Require a label and separator. Never infer, reorder or assign a priority from prose.
const RANK = /^\s*(?:[\u{1F534}\u{1F535}\u{1F7E0}-\u{1F7E4}]\uFE0F?\s*)?(P[0-3])\s*(?:[|｜:：·]|[-–—]\s)\s*/iu;

function priorityTitle(tokens: Token[]) {
  // The whole heading is bold. Unwrap leading emphasis to handle **P1** and
  // **P1 | Title** without re-parsing the rest or losing reference links.
  const parts = tokens.flatMap<Token>(part => part.type === "strong" && part.tokens ? part.tokens : part);
  let prefix = "", n = 0;
  for (const part of parts) {
    if (part.type !== "text") break;
    prefix += part.text;
    n++;
  }
  const match = prefix.match(RANK);
  if (!match) return null;
  const title = prefix.slice(match[0].length);
  if (!title && n === parts.length) return null;
  return { level: match[1].toUpperCase(), title: <>{plain(title)}{inline(parts.slice(n))}</> };
}

export function cleanExternalUrl(raw: string): string {
  try {
    const url = new URL(raw);
    // Mutating searchParams re-encodes *all* fields, even when no UTM
    // parameter is present. Keep opaque selectors and repeated fields intact.
    if (url.search) {
      const fields = url.search.slice(1).split("&");
      const kept = fields.filter(field => {
        const key = field.split("=", 1)[0];
        try { return !/^utm_/i.test(decodeURIComponent(key)); }
        catch { return true; }
      });
      if (kept.length !== fields.length) url.search = kept.join("&");
    }
    return url.toString();
  } catch { return raw; }
}

function plain(text: string) {
  return text.split(TRAVEL_TOKEN).map((value, i) => i % 2 === 0 ? value :
    <span key={i} className={value.includes(":") ? "msg-time tnum" : "msg-code-pill tnum"}>{value}</span>);
}

// Only render known tokens into React nodes. Raw HTML stays text and Markdown
// images never trigger requests, even in old chats or partial streaming output.
function inline(tokens: Token[] = []): ReactNode {
  return tokens.map((token, i) => {
    switch (token.type) {
      case "strong": return <strong key={i} className="msg-strong">{inline(token.tokens)}</strong>;
      case "em": return <em key={i}>{inline(token.tokens)}</em>;
      case "del": return <del key={i}>{inline(token.tokens)}</del>;
      case "codespan": return <code key={i} className="msg-code">{token.text}</code>;
      case "br": return <br key={i} />;
      case "link": return /^https?:\/\/[^\s]+$/i.test(token.href)
        ? <a key={i} className="msg-ext-link" href={cleanExternalUrl(token.href)} target="_blank" rel="noopener noreferrer">{inline(token.tokens)}</a>
        : <Fragment key={i}>{inline(token.tokens)}</Fragment>;
      case "text": return <Fragment key={i}>{plain(token.text)}</Fragment>;
      case "checkbox": return null;
      case "escape": return token.text;
      case "image": return token.text || token.raw;
      default: return token.raw;
    }
  });
}

export function renderInlineRich(text: string): ReactNode {
  try { return inline(Lexer.lexInline(text, OPTIONS)); }
  catch { return text; }
}

const ENTRY_FIELD = /^(入境航班 \/ Arrival flight|首晚住宿 \/ First hotel|地址 \/ Address|申报 \/ Declaration)\u3000(.+)$/;

function EntryField({ label, value }: { label: string; value: string }) {
  const { t, toast } = useApp();
  async function copy() {
    try { await navigator.clipboard.writeText(value); toast(t("copiedGeneric")); }
    catch { toast(t("entryCopyFailed")); }
  }
  return <div className="chat-entry-field">
    <div><small className="muted">{label}</small><span>{value}</span></div>
    {!value.startsWith("—") && <button type="button" className="btn sm" aria-label={t("entryCopy") + " " + label} title={t("entryCopy")}
      onClick={() => void copy()}><Copy size={16} /></button>}
  </div>;
}

function CodeBlock({ token, tail }: { token: Tokens.Code; tail: ReactNode }) {
  const { t, toast } = useApp();
  const language = token.lang?.trim().split(/\s+/, 1)[0];
  async function copyCode() {
    try { await navigator.clipboard.writeText(token.text); toast(t("copiedGeneric")); }
    catch { toast(t("actionFailed")); }
  }
  return <div className="reply-code">
    <div>
      <span>{language || t("chatCodeBlock")}</span>
      <button type="button" className="icon-btn" disabled={!!tail} onClick={() => void copyCode()}
        aria-label={t("chatCopyCode")} title={t("chatCopyCode")}><Copy size={15} strokeWidth={1.65} aria-hidden="true" /></button>
    </div>
    <pre tabIndex={0}><code>{token.text}{tail}</code></pre>
  </div>;
}

function lines(token: Tokens.Paragraph | Tokens.Text) {
  const rows: Token[][] = [[]];
  for (const part of token.tokens ?? []) {
    if (part.type === "br") rows.push([]);
    else rows[rows.length - 1].push(part);
  }
  return rows.map(tokens => ({ type: "line", raw: tokens.map(t => t.raw).join(""), tokens }));
}

// With a missing blank line after a table, GFM can silently truncate the
// following sentence to the header width. Preserve unmatched lines as prose.
function tableBlocks(table: Tokens.Table): Token[] {
  const rows = table.raw.trimEnd().split("\n").slice(2);
  const end = rows.findIndex(row => {
    const body = row.trim().replace(/\\./g, "_").replace(/^\||\|$/g, "");
    return body.split("|").length > table.header.length || (table.header.length > 1 && !row.includes("|"));
  });
  if (end < 0) return [table];
  return [
    { ...table, rows: table.rows.slice(0, end) },
    ...rows.slice(end).map(raw => ({ type: "line", raw, tokens: Lexer.lexInline(raw, OPTIONS) })),
  ];
}

function replyBlocks(tokens: Token[], caret: boolean): ReactNode {
  const blocks = tokens.flatMap<Token>(token => {
    if (token.type === "space" || token.type === "def" || token.type === "checkbox") return [];
    if (token.type === "table") return tableBlocks(token as Tokens.Table);
    if (token.type !== "paragraph" && token.type !== "text") return token;
    // The original chat format also used Chinese list markers. Only normalize
    // prose here, never fenced examples, URLs or the string used for copying.
    const md = token.text.replace(/^([•·])\s+/gm, "- ").replace(/^(\d{1,9})、\s+/gm, "$1. ");
    if (md !== token.text) return Lexer.lex(md, OPTIONS).flatMap<Token>(part =>
      part.type === "paragraph" ? lines(part as Tokens.Paragraph) : part);
    return lines(token as Tokens.Paragraph);
  });
  const cursor = caret ? <span className="msg-stream-caret" aria-hidden="true" /> : null;
  if (!blocks.length) return cursor;
  return blocks.map((token, i) => {
    const tail = i === blocks.length - 1 ? cursor : null;
    switch (token.type) {
      case "heading":
      case "line": {
        const text = (token.type === "heading" ? token.text : token.raw).trim();
        const field = text.match(ENTRY_FIELD);
        if (field) return <EntryField key={i} label={field[1]} value={field[2].trim()} />;
        const rank = priorityTitle(token.tokens ?? []);
        if (rank) {
          const { level } = rank;
          return <h4 key={i} className="reply-priority">
            <span className="reply-rank tnum" data-rank={level}>{level}</span>
            <span>{rank.title}{tail}</span>
          </h4>;
        }
        if (token.type === "heading") {
          const Heading = token.depth <= 2 ? "h3" : "h4";
          return <Heading key={i}>{inline(token.tokens)}{tail}</Heading>;
        }
        return <p className="msg-p" key={i}>{inline(token.tokens)}{tail}</p>;
      }
      case "list": {
        const List = token.ordered ? "ol" : "ul";
        return <List className="msg-list" key={i} start={token.start || undefined}>
          {token.items.map((item: Tokens.ListItem, index: number) =>
            <li key={index} className={item.task ? "reply-check" : undefined}>{item.task && <input type="checkbox" disabled checked={item.checked} />}{
              replyBlocks(item.tokens, !!tail && index === token.items.length - 1)
            }</li>)}
        </List>;
      }
      case "blockquote": return <blockquote key={i}>{replyBlocks(token.tokens ?? [], !!tail)}</blockquote>;
      case "code": return <CodeBlock key={i} token={token as Tokens.Code} tail={tail} />;
      case "hr": return <hr key={i} />;
      case "table": {
        const cells = (row: Tokens.TableCell[]) => row.map((cell, col) => {
          const Cell = cell.header ? "th" : "td";
          return <Cell key={col} style={{ textAlign: cell.align ?? undefined }}>{inline(cell.tokens)}</Cell>;
        });
        return <div key={i} className="reply-table" tabIndex={0}>
          <table>
            <thead><tr>{cells(token.header)}</tr></thead>
            <tbody>{token.rows.map((row: Tokens.TableCell[], n: number) => <tr key={n}>{cells(row)}</tr>)}</tbody>
          </table>
        </div>;
      }
      default: return <p className="msg-p" key={i}>{token.raw}{tail}</p>;
    }
  });
}

export function RichChatText({ text, caret = false }: { text: string; caret?: boolean }) {
  const body = useMemo(() => {
    try { return replyBlocks(Lexer.lex(text, OPTIONS), caret); }
    catch { return <p className="msg-p">{text}</p>; }
  }, [text, caret]);
  return text || caret ? <div className="msg-prose">{body}</div> : null;
}
