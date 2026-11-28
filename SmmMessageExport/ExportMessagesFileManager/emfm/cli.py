"""Command line: emfm info | chats | read | mine | merge."""
import argparse
import json
import os
import re
import sys
from typing import List

from . import VERSION
from .filters import check_date, collect, message_filter, select_conversations, with_messages
from .loader import ExportError, load
from .writers import EXTENSIONS, FORMATS, WRITERS, write_xml_export


def _emit(text: str, out: str, encoding: str = 'utf-8') -> None:
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, 'w', encoding=encoding, newline='') as f:
            f.write(text)
        print(f'Saved {out}', file=sys.stderr)
    else:
        sys.stdout.write(text)


def _types(values: List[str]) -> List[str]:
    return [t.strip() for v in values or [] for t in v.split(',') if t.strip()]


def _safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', s).strip(' ._')
    return s[:80] or 'chat'


# ---------- commands ----------


def cmd_info(a) -> None:
    ex = load(a.files)
    convs = ex.conversations
    msgs = [m for c in convs for m in c.messages]
    times = sorted(m.time for m in msgs)
    mine = [m for m in msgs if m.is_me]
    types = {}
    for m in msgs:
        types[m.type] = types.get(m.type, 0) + 1
    lines = [
        f'Files:          {", ".join(ex.sources)}',
        f'Platform:       {ex.platform}',
        f'Exported at:    {ex.exported_at}  ({ex.exporter})',
        f'Owner:          {ex.owner_name} ({ex.owner_id})',
        f'Chats:          {len(convs)}  (friend {sum(c.type == "friend" for c in convs)}, '
        f'group {sum(c.type == "group" for c in convs)}, empty {sum(not c.messages for c in convs)})',
        f'Messages:       {len(msgs)}  (mine {len(mine)}, my text {sum(1 for m in mine if m.text.strip())})',
        f'Date range:     {times[0][:10] if times else "-"} – {times[-1][:10] if times else "-"}',
        f'Incomplete:     {sum(not c.history_complete for c in convs)} chats with missing older history',
        'Message types:  ' + ', '.join(f'{k} {v}' for k, v in sorted(types.items(), key=lambda kv: -kv[1])),
    ]
    print('\n'.join(lines))


SORTS = {
    'messages': (lambda c: len(c.messages), True),
    'mine': (lambda c: c.mine_count, True),
    'last': (lambda c: c.last_at, True),
    'first': (lambda c: c.first_at, False),
    'title': (lambda c: c.title.casefold(), False),
}


def cmd_chats(a) -> None:
    ex = load(a.files)
    convs = [c for c in select_conversations(ex, a.chat, a.type) if len(c.messages) >= a.min_messages]
    key, rev = SORTS[a.sort]
    convs.sort(key=key, reverse=rev)
    if a.limit:
        convs = convs[:a.limit]
    rows = [{'id': c.id, 'type': c.type, 'title': c.title, 'messages': len(c.messages), 'mine': c.mine_count,
             'first': c.first_at[:10], 'last': c.last_at[:10],
             'historyComplete': c.history_complete} for c in convs]
    if a.format == 'json':
        _emit(json.dumps(rows, ensure_ascii=False, indent=2) + '\n', a.out)
    elif a.format == 'csv':
        import csv
        import io
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(rows[0]) if rows else ['id'], lineterminator='\n')
        w.writeheader()
        w.writerows(rows)
        _emit(buf.getvalue(), a.out)
    else:
        tw = max([5] + [len(r['title']) for r in rows])
        tw = min(tw, 40)
        out = [f'{"#":>4}  {"title":<{tw}}  {"type":<6}  {"msgs":>6}  {"mine":>6}  {"first":<10}  {"last":<10}  id']
        for i, r in enumerate(rows, 1):
            title = r['title'] if len(r['title']) <= tw else r['title'][:tw - 1] + '…'
            flag = '' if r['historyComplete'] else '  (incomplete)'
            out.append(f'{i:>4}  {title:<{tw}}  {r["type"]:<6}  {r["messages"]:>6}  {r["mine"]:>6}  '
                       f'{r["first"] or "-":<10}  {r["last"] or "-":<10}  {r["id"]}{flag}')
        out.append(f'\n{len(rows)} chats, {sum(r["messages"] for r in rows)} messages '
                   f'({sum(r["mine"] for r in rows)} mine)')
        _emit('\n'.join(out) + '\n', a.out)


def _messages(a, mine_only: bool) -> None:
    ex = load(a.files)
    convs = select_conversations(ex, a.chat, a.type)
    types = _types(a.msg_type)
    keep = message_filter(
        since=check_date(a.since, '--since'), until=check_date(a.until, '--until'),
        sender='me' if mine_only else (a.sender or ''), types=types,
        need_text=mine_only and not types and not a.include_media, search=a.search or '')
    filtering = bool(mine_only or a.since or a.until or types or a.search or getattr(a, 'sender', None))
    groups = collect(convs, keep, with_context=mine_only and a.context, drop_empty=filtering)

    def render(gs) -> str:
        if a.format == 'xml':
            return write_xml_export(ex, [with_messages(c, items) for c, items in gs])
        return WRITERS[a.format](gs, mine_only)

    # CSV files get a byte order mark so Excel shows Vietnamese and other non-Latin text correctly.
    encoding = 'utf-8-sig' if a.format == 'csv' else 'utf-8'
    if a.split:
        os.makedirs(a.split, exist_ok=True)
        for c, items in groups:
            path = os.path.join(a.split, f'{_safe_name(c.title)}_{_safe_name(c.id)}.{EXTENSIONS[a.format]}')
            with open(path, 'w', encoding=encoding, newline='') as f:
                f.write(render([(c, items)]))
        print(f'Saved {len(groups)} files to {a.split}', file=sys.stderr)
    else:
        _emit(render(groups), a.out, encoding)
    total = sum(len(items) for _, items in groups)
    if a.out or a.split:
        print(f'{len(groups)} chats, {total} messages', file=sys.stderr)


def cmd_merge(a) -> None:
    ex = load(a.files)
    _emit(write_xml_export(ex, ex.conversations), a.out)
    print(f'{len(ex.conversations)} chats, {ex.message_count} messages from {len(a.files)} files', file=sys.stderr)


# ---------- parser ----------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog='emfm', description='Work with smm-chat-export XML files (ZaloMessagesExport and others).',
        epilog='Run "emfm <command> -h" for the options of a command.')
    p.add_argument('--version', action='version', version=f'emfm {VERSION}')
    sub = p.add_subparsers(dest='command', metavar='command')
    sub.required = True

    def files(sp):
        sp.add_argument('files', nargs='+', metavar='FILE.xml',
                        help='one or more export files; the same chat in several files is merged')

    def chat_filters(sp):
        sp.add_argument('--chat', action='append', default=[], metavar='TEXT',
                        help='chat id, or text in the chat name (accents ignored); repeatable')
        sp.add_argument('--type', choices=['friend', 'group'], help='only friend or only group chats')

    def message_opts(sp, mine: bool):
        files(sp)
        chat_filters(sp)
        sp.add_argument('--since', default='', metavar='DATE', help='from this date: 2025, 2025-03 or 2025-03-14')
        sp.add_argument('--until', default='', metavar='DATE', help='up to and including this date')
        sp.add_argument('--search', metavar='TEXT', help='only messages whose text contains TEXT (accents ignored)')
        sp.add_argument('--msg-type', action='append', metavar='TYPE',
                        help='only these message types, e.g. text or photo,video; repeatable')
        if mine:
            sp.add_argument('--include-media', action='store_true',
                            help='also messages without text (photos, stickers…); default: text only')
            sp.add_argument('--context', action='store_true',
                            help="add the other person's message that each of your messages answers")
        else:
            sp.add_argument('--sender', choices=['me', 'friend'], help='only messages from me or from others')
        sp.add_argument('--format', choices=FORMATS, default='text', help='output format (default: text)')
        out = sp.add_mutually_exclusive_group()
        out.add_argument('--out', '-o', default='', metavar='FILE', help='write to FILE instead of the screen')
        out.add_argument('--split', metavar='DIR', help='write one file per chat into DIR')

    sp = sub.add_parser('info', help='summary of export files')
    files(sp)
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser('chats', help='list chats with message counts')
    files(sp)
    chat_filters(sp)
    sp.add_argument('--sort', choices=list(SORTS), default='messages', help='sort order (default: messages)')
    sp.add_argument('--min-messages', type=int, default=0, metavar='N', help='hide chats with fewer messages')
    sp.add_argument('--limit', type=int, default=0, metavar='N', help='show only the first N chats')
    sp.add_argument('--format', choices=['table', 'csv', 'json'], default='table')
    sp.add_argument('--out', '-o', default='', metavar='FILE')
    sp.set_defaults(func=cmd_chats)

    sp = sub.add_parser('read', help='read chats: all messages from everyone')
    message_opts(sp, mine=False)
    sp.set_defaults(func=lambda a: _messages(a, mine_only=False))

    sp = sub.add_parser('mine', help='extract only my messages')
    message_opts(sp, mine=True)
    sp.set_defaults(func=lambda a: _messages(a, mine_only=True))

    sp = sub.add_parser('merge', help='combine several export files into one XML file')
    files(sp)
    sp.add_argument('--out', '-o', required=True, metavar='FILE')
    sp.set_defaults(func=cmd_merge)
    return p


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except (ExportError, ValueError) as e:
        print(f'emfm: error: {e}', file=sys.stderr)
        return 2
    except BrokenPipeError:  # e.g. piped into `head`
        sys.stderr.close()
    return 0
