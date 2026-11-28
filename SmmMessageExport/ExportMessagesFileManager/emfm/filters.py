"""Choosing conversations and messages."""
import re
import unicodedata
from dataclasses import replace
from typing import Callable, List, Optional, Sequence, Tuple

from .model import Conversation, Export, Message

# (message, context) where context is the other person's message just before it, or None.
Item = Tuple[Message, Optional[Message]]
Group = Tuple[Conversation, List[Item]]

_DATE = re.compile(r'^\d{4}(-\d{2}(-\d{2})?)?$')


def fold(s: str) -> str:
    """Lower-case and drop accents, so "linh" matches "Lĩnh" and "do" matches "Đỗ"."""
    s = unicodedata.normalize('NFD', s.replace('đ', 'd').replace('Đ', 'D'))
    return ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn').casefold()


def check_date(value: str, flag: str) -> str:
    if value and not _DATE.match(value):
        raise ValueError(f'{flag} must look like 2025, 2025-03 or 2025-03-14 (got "{value}")')
    return value


def select_conversations(ex: Export, chats: Sequence[str] = (), ctype: str = '') -> List[Conversation]:
    wanted = [fold(c) for c in chats]
    out = []
    for c in ex.conversations:
        if ctype and c.type != ctype:
            continue
        if wanted and not any(w == fold(c.id) or w in fold(c.title) for w in wanted):
            continue
        out.append(c)
    return out


def message_filter(since: str = '', until: str = '', sender: str = '', types: Sequence[str] = (),
                   need_text: bool = False, search: str = '') -> Callable[[Message], bool]:
    types = set(types)
    needle = fold(search) if search else ''

    def ok(m: Message) -> bool:
        if since and m.time[:len(since)] < since:
            return False
        if until and m.time[:len(until)] > until:
            return False
        if sender and m.sender != sender:
            return False
        if types and m.type not in types:
            return False
        if need_text and not m.text.strip():
            return False
        if needle and needle not in fold(m.text):
            return False
        return True

    return ok


def collect(convs: List[Conversation], keep: Callable[[Message], bool], with_context: bool = False,
            drop_empty: bool = True) -> List[Group]:
    """Messages that pass `keep`, per conversation. With `with_context`, each message also gets
    the latest message from someone else before it (looked up among all messages)."""
    groups = []
    for c in convs:
        items: List[Item] = []
        last_other: Optional[Message] = None
        for m in c.messages:
            if keep(m):
                items.append((m, last_other if with_context else None))
            if not m.is_me:
                last_other = m
        if items or not drop_empty:
            groups.append((c, items))
    return groups


def with_messages(c: Conversation, items: List[Item]) -> Conversation:
    return replace(c, messages=[m for m, _ in items])
