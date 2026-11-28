"""Output formats: text, md, lines, csv, json, jsonl, xml."""
import csv
import io
import json
from typing import List

from . import VERSION
from .filters import Group
from .model import Conversation, Export, Message

FORMATS = ('text', 'md', 'lines', 'csv', 'json', 'jsonl', 'xml')

# ---------- readable formats ----------


def _when(t: str) -> str:
    return t[:16].replace('T', ' ')


def _short(s: str, n: int = 60) -> str:
    s = ' '.join(s.split())
    return s if len(s) <= n else s[:n - 1] + '…'


def body(m: Message) -> str:
    parts = []
    if m.quote_text or m.quote_sender:
        parts.append(f'[↪ {m.quote_sender or "?"}: {_short(m.quote_text)}]')
    if m.type == 'recalled':
        parts.append('[recalled]')
    if m.text:
        parts.append(m.text)
    for a in m.attachments:
        parts.append(f'[{a.kind}: {a.name}]' if a.name else f'[{a.kind}]')
    if not parts:
        parts.append(f'[{m.type}]')
    return ' '.join(parts)


def _indent(s: str, pad: str) -> str:
    return s.replace('\n', '\n' + pad)


def _header(c: Conversation, items, mine_only: bool) -> str:
    n = len(items)
    bits = [c.title or c.id, c.type, f'{n} {"of my messages" if mine_only else "messages"}']
    if items and not mine_only:
        bits.append(f'{items[0][0].date} – {items[-1][0].date}')
    if not c.history_complete and not mine_only:
        bits.append(f'history before {c.history_limited_before or "?"} missing')
    return ' · '.join(bits)


# "Only my messages" in text and Markdown has no dates, times or sender names: just what you wrote.

def write_text(groups: List[Group], mine_only: bool) -> str:
    out = []
    for c, items in groups:
        out.append(f'=== {_header(c, items, mine_only)} ===')
        shown = None
        for m, ctx in items:
            if mine_only:
                if ctx is not None and ctx is not shown:
                    shown = ctx
                    out.append(f'  > {ctx.sender_name}: {_indent(body(ctx), "    ")}')
                out.append('- ' + _indent(body(m), '  '))
                continue
            if ctx is not None and ctx is not shown:
                shown = ctx
                out.append(f'                  > {ctx.sender_name}: {_indent(body(ctx), "                    ")}')
            prefix = f'{_when(m.time)}  {m.sender_name}: '
            out.append(prefix + _indent(body(m), ' ' * len(prefix)))
        out.append('')
    return '\n'.join(out)


def write_md(groups: List[Group], mine_only: bool) -> str:
    out = []
    for c, items in groups:
        out.append(f'## {_header(c, items, mine_only)}\n')
        day = ''
        shown = None
        for m, ctx in items:
            if mine_only:
                if ctx is not None and ctx is not shown:
                    shown = ctx
                    out.append(f'\n> {ctx.sender_name}: {_indent(body(ctx), "> ")}\n')
                out.append(f'- {_indent(body(m), "  ")}')
                continue
            if m.date != day:
                day = m.date
                out.append(f'\n### {day}\n')
            if ctx is not None and ctx is not shown:
                shown = ctx
                out.append(f'> {ctx.sender_name}: {_indent(body(ctx), "> ")}\n>')
            out.append(f'- **{m.time[11:16]}** {m.sender_name}: {_indent(body(m), "  ")}')
        out.append('')
    return '\n'.join(out)


def write_lines(groups: List[Group], mine_only: bool) -> str:
    """Just the message text, one message per line (line breaks inside a message become " / ")."""
    return ''.join(' / '.join(m.text.splitlines()) + '\n' for _, items in groups for m, _ in items if m.text.strip())


# ---------- data formats ----------

FIELDS = ['platform', 'conversationId', 'conversationTitle', 'conversationType', 'messageId', 'time',
          'sender', 'senderId', 'senderName', 'type', 'text', 'replyTo', 'quoteSender', 'quoteText',
          'attachments', 'contextSender', 'contextTime', 'contextText']


def row(c: Conversation, m: Message, ctx, flat: bool) -> dict:
    atts = [{'kind': a.kind, 'name': a.name, 'url': a.url} for a in m.attachments]
    d = {
        'platform': c.platform, 'conversationId': c.id, 'conversationTitle': c.title,
        'conversationType': c.type, 'messageId': m.id, 'time': m.time, 'sender': m.sender,
        'senderId': m.sender_id, 'senderName': m.sender_name, 'type': m.type, 'text': m.text,
        'replyTo': m.reply_to, 'quoteSender': m.quote_sender, 'quoteText': m.quote_text,
        'attachments': '; '.join(a['kind'] + (':' + (a['name'] or a['url']) if a['name'] or a['url'] else '')
                                 for a in atts) if flat else atts,
    }
    if ctx is not None:
        d.update(contextSender=ctx.sender_name, contextTime=ctx.time, contextText=body(ctx))
    return d


def write_csv(groups: List[Group], mine_only: bool) -> str:
    has_ctx = any(ctx is not None for _, items in groups for _, ctx in items)
    fields = FIELDS if has_ctx else FIELDS[:-3]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
    w.writeheader()
    for c, items in groups:
        for m, ctx in items:
            w.writerow(row(c, m, ctx, flat=True))
    return buf.getvalue()


def write_json(groups: List[Group], mine_only: bool) -> str:
    rows = [row(c, m, ctx, flat=False) for c, items in groups for m, ctx in items]
    return json.dumps(rows, ensure_ascii=False, indent=2) + '\n'


def write_jsonl(groups: List[Group], mine_only: bool) -> str:
    return ''.join(json.dumps(row(c, m, ctx, flat=False), ensure_ascii=False, separators=(',', ':')) + '\n'
                   for c, items in groups for m, ctx in items)


# ---------- XML (smm-chat-export 1.0, same layout as ZaloMessagesExport) ----------


def _esc(s: str) -> str:
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _attrs(pairs) -> str:
    out = ''
    for k, v in pairs:
        if v is None or v == '':
            continue
        v = _esc(str(v)).replace('"', '&quot;').replace('\r', '&#13;').replace('\n', '&#10;').replace('\t', '&#9;')
        out += f' {k}="{v}"'
    return out


def _xml_message(m: Message) -> str:
    head = _attrs([('id', m.id), ('sender', m.sender), ('senderId', m.sender_id), ('time', m.time),
                   ('type', m.type), ('replyTo', m.reply_to), ('sourceType', m.source_type)])
    inner = []
    if m.quote_text or m.quote_sender:
        inner.append(f'      <quote{_attrs([("senderName", m.quote_sender)])}>{_esc(m.quote_text)}</quote>')
    if m.text:
        inner.append(f'      <text>{_esc(m.text)}</text>')
    for a in m.attachments:
        inner.append(f'      <attachment{_attrs([("kind", a.kind), ("name", a.name), ("url", a.url)])}/>')
    if not inner:
        return f'    <message{head}/>'
    return f'    <message{head}>\n' + '\n'.join(inner) + '\n    </message>'


def write_xml_export(ex: Export, convs: List[Conversation]) -> str:
    friends = [c for c in convs if c.type != 'group']
    groups = [c for c in convs if c.type == 'group']
    exporter = ex.exporter if len(ex.sources) == 1 else f'ExportMessagesFileManager/{VERSION}'
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<chatExport' + _attrs([('schemaVersion', ex.schema_version or '1.0'), ('platform', ex.platform),
                                   ('exportedAt', ex.exported_at), ('exporter', exporter),
                                   ('friendChats', len(friends)), ('groupChats', len(groups))]) + '>']
    if ex.owner_id or ex.owner_name:
        out.append(f'  <owner{_attrs([("id", ex.owner_id), ("name", ex.owner_name)])}/>')
    for c in friends + groups:
        out.append('  <conversation' + _attrs([
            ('id', c.id), ('type', c.type), ('title', c.title),
            ('platform', c.platform if ex.platform == 'mixed' else ''),
            ('messageCount', len(c.messages)), ('firstMessageAt', c.first_at), ('lastMessageAt', c.last_at),
            ('historyComplete', 'true' if c.history_complete else 'false'),
            ('historyLimitedBefore', '' if c.history_complete else c.history_limited_before)]) + '>')
        out.append('    <participants>')
        for p in c.participants:
            out.append(f'      <participant{_attrs([("id", p.id), ("name", p.name), ("isMe", "true" if p.is_me else "")])}/>')
        out.append('    </participants>')
        out.extend(_xml_message(m) for m in c.messages)
        out.append('  </conversation>')
    out.append('</chatExport>')
    return '\n'.join(out) + '\n'


WRITERS = {'text': write_text, 'md': write_md, 'lines': write_lines, 'csv': write_csv,
           'json': write_json, 'jsonl': write_jsonl}
EXTENSIONS = {'text': 'txt', 'md': 'md', 'lines': 'txt', 'csv': 'csv', 'json': 'json', 'jsonl': 'jsonl', 'xml': 'xml'}
