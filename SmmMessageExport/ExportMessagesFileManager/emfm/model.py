"""In-memory model of an smm-chat-export file (schema 1.0)."""
from dataclasses import dataclass, field
from typing import List


@dataclass
class Attachment:
    kind: str
    name: str = ''
    url: str = ''


@dataclass
class Participant:
    id: str
    name: str = ''
    is_me: bool = False


@dataclass
class Message:
    id: str
    sender: str            # 'me' or 'friend'
    sender_id: str
    time: str              # ISO 8601 with offset, as written in the file
    type: str = 'text'
    text: str = ''
    reply_to: str = ''
    quote_sender: str = ''
    quote_text: str = ''
    attachments: List[Attachment] = field(default_factory=list)
    source_type: str = ''
    sender_name: str = ''  # resolved from participants / owner when loading

    @property
    def is_me(self) -> bool:
        return self.sender == 'me'

    @property
    def date(self) -> str:
        return self.time[:10]


@dataclass
class Conversation:
    id: str
    type: str              # 'friend' or 'group'
    title: str
    platform: str = ''
    history_complete: bool = True
    history_limited_before: str = ''
    participants: List[Participant] = field(default_factory=list)
    messages: List[Message] = field(default_factory=list)

    @property
    def first_at(self) -> str:
        return self.messages[0].time if self.messages else ''

    @property
    def last_at(self) -> str:
        return self.messages[-1].time if self.messages else ''

    @property
    def mine_count(self) -> int:
        return sum(1 for m in self.messages if m.is_me)


@dataclass
class Export:
    platform: str
    exported_at: str = ''
    exporter: str = ''
    schema_version: str = '1.0'
    owner_id: str = ''
    owner_name: str = ''
    conversations: List[Conversation] = field(default_factory=list)
    sources: List[str] = field(default_factory=list)

    @property
    def message_count(self) -> int:
        return sum(len(c.messages) for c in self.conversations)
