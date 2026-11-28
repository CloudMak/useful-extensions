"""Read smm-chat-export XML files and merge several of them."""
import copy
import xml.etree.ElementTree as ET
from typing import Iterable, List

from .model import Attachment, Conversation, Export, Message, Participant


class ExportError(Exception):
    pass


def _message(el, conv_title: str, conv_type: str, names: dict, owner_name: str) -> Message:
    text_el = el.find('text')
    quote_el = el.find('quote')
    m = Message(
        id=el.get('id', ''),
        sender='me' if el.get('sender') == 'me' else 'friend',
        sender_id=el.get('senderId', ''),
        time=el.get('time', ''),
        type=el.get('type', 'text'),
        text=(text_el.text or '') if text_el is not None else '',
        reply_to=el.get('replyTo', ''),
        quote_sender=quote_el.get('senderName', '') if quote_el is not None else '',
        quote_text=(quote_el.text or '') if quote_el is not None else '',
        attachments=[Attachment(a.get('kind', ''), a.get('name', ''), a.get('url', ''))
                     for a in el.findall('attachment')],
        source_type=el.get('sourceType', ''),
    )
    if m.is_me:
        m.sender_name = owner_name or 'me'
    else:
        m.sender_name = names.get(m.sender_id) or (conv_title if conv_type == 'friend' else m.sender_id)
    return m


def load_file(path: str) -> Export:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        raise ExportError(f'{path}: not valid XML ({e})')
    except OSError as e:
        raise ExportError(f'{path}: {e.strerror}')
    if root.tag != 'chatExport':
        raise ExportError(f'{path}: not an smm-chat-export file (root element is <{root.tag}>)')

    owner = root.find('owner')
    ex = Export(
        platform=root.get('platform', ''),
        exported_at=root.get('exportedAt', ''),
        exporter=root.get('exporter', ''),
        schema_version=root.get('schemaVersion', '1.0'),
        owner_id=owner.get('id', '') if owner is not None else '',
        owner_name=owner.get('name', '') if owner is not None else '',
        sources=[path],
    )
    for c in root.findall('conversation'):
        parts = [Participant(p.get('id', ''), p.get('name', ''), p.get('isMe') == 'true')
                 for p in c.findall('participants/participant')]
        names = {p.id: p.name for p in parts if p.name}
        conv = Conversation(
            id=c.get('id', ''),
            type='group' if c.get('type') == 'group' else 'friend',
            title=c.get('title', ''),
            platform=c.get('platform') or ex.platform,
            history_complete=c.get('historyComplete', 'true') == 'true',
            history_limited_before=c.get('historyLimitedBefore', ''),
            participants=parts,
        )
        conv.messages = [_message(m, conv.title, conv.type, names, ex.owner_name) for m in c.findall('message')]
        conv.messages.sort(key=lambda m: m.time)
        ex.conversations.append(conv)
    return ex


def merge(exports: Iterable[Export]) -> Export:
    """Combine exports; the same chat in several files is merged by message id (newest file wins)."""
    exports = sorted(exports, key=lambda e: e.exported_at)
    if not exports:
        raise ExportError('no input files')
    if len(exports) == 1:
        return exports[0]
    newest = exports[-1]
    platforms = {e.platform for e in exports}
    out = Export(
        platform=newest.platform if len(platforms) == 1 else 'mixed',
        exported_at=newest.exported_at,
        exporter=newest.exporter,
        owner_id=newest.owner_id,
        owner_name=newest.owner_name,
        sources=[s for e in exports for s in e.sources],
    )
    by_key = {}
    for e in exports:
        for c in e.conversations:
            key = (c.platform, c.id)
            if key not in by_key:
                by_key[key] = copy.deepcopy(c)
                out.conversations.append(by_key[key])
                continue
            cur = by_key[key]
            msgs = {m.id: m for m in cur.messages}
            msgs.update({m.id: m for m in c.messages})
            cur.messages = sorted(msgs.values(), key=lambda m: m.time)
            cur.title = c.title or cur.title
            cur.participants = c.participants or cur.participants
            if cur.history_complete or c.history_complete:
                cur.history_complete, cur.history_limited_before = True, ''
            else:
                dates = [d for d in (cur.history_limited_before, c.history_limited_before) if d]
                cur.history_limited_before = min(dates) if dates else ''
    return out


def load(paths: List[str]) -> Export:
    return merge(load_file(p) for p in paths)
