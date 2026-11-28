// Run: node --test tests/*.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { execFileSync } = require('node:child_process');
const X = require('../src/chatExportXml.js');

function wellFormed(xml) {
  // xmllint ships with macOS; exits non-zero on malformed XML.
  execFileSync('xmllint', ['--noout', '-'], { input: xml });
}

const model = {
  platform: 'zalo',
  exporter: 'test/1.0',
  exportedAt: Date.UTC(2026, 10, 27, 15, 0, 0),
  owner: { id: '500', name: 'Alex' },
  conversations: [
    {
      id: 'g42',
      type: 'group',
      title: 'Board games',
      historyComplete: true,
      participants: [{ id: '500', name: 'Alex', isMe: true }, { id: '9', name: 'Anna' }],
      messages: [{ id: 'g1', senderId: '9', isMe: false, time: 500, type: 'text', text: 'hi all' }],
    },
    {
      id: '377',
      type: 'friend',
      title: 'Linh "L" <Tran> & co',
      historyComplete: false,
      historyLimitedBefore: new Date(2026, 10, 13),
      participants: [
        { id: '500', name: 'Alex', isMe: true },
        { id: '377', name: 'Linh Tran' },
      ],
      messages: [
        { id: 'b', senderId: '500', isMe: true, time: 2000, type: 'text', text: 'second\nline 2', replyTo: { id: 'a', senderName: 'Linh Tran', text: 'first <q>' } },
        { id: 'a', senderId: '377', isMe: false, time: 1000, type: 'text', text: 'bad\u0001char & emoji 😀' },
        { id: 'c', senderId: '377', isMe: false, time: 3000, type: 'photo', attachments: [{ kind: 'photo' }] },
        { id: 'd', senderId: '377', isMe: false, time: 4000, type: 'recalled' },
      ],
    },
  ],
};

test('builds well-formed XML', () => {
  const xml = X.build(model);
  wellFormed(xml);
  assert.match(xml, /^<\?xml version="1.0" encoding="UTF-8"\?>\n<chatExport schemaVersion="1.0" platform="zalo"/);
});

test('escapes text and attributes, strips invalid XML chars', () => {
  const xml = X.build(model);
  assert.ok(xml.includes('title="Linh &quot;L&quot; &lt;Tran&gt; &amp; co"'));
  assert.ok(xml.includes('<text>badchar &amp; emoji 😀</text>'));
  assert.ok(xml.includes('<text>second\nline 2</text>'));
  assert.ok(xml.includes('<quote senderName="Linh Tran">first &lt;q&gt;</quote>'));
});

test('sorts messages by time and fills conversation summary', () => {
  const xml = X.build(model);
  const ids = [...xml.matchAll(/<message id="(\w)"/g)].map((m) => m[1]);
  assert.deepStrictEqual(ids, ['a', 'b', 'c', 'd']);
  assert.ok(xml.includes('messageCount="4"'));
  assert.ok(xml.includes('historyComplete="false"'));
  assert.ok(xml.includes('historyLimitedBefore="2026-11-13"'));
});

test('message attributes: sender me/friend, replyTo, self-closing empty message', () => {
  const xml = X.build(model);
  assert.match(xml, /<message id="b" sender="me" senderId="500" time="[^"]+" type="text" replyTo="a">/);
  assert.match(xml, /<message id="a" sender="friend" senderId="377"/);
  assert.match(xml, /<message id="d" sender="friend" senderId="377" time="[^"]+" type="recalled"\/>/);
  assert.ok(xml.includes('<attachment kind="photo"/>'));
});

test('friend chats come before group chats, with counts on the root', () => {
  const xml = X.build(model);
  assert.match(xml, /<chatExport [^>]*friendChats="1" groupChats="1">/);
  const types = [...xml.matchAll(/<conversation id="\w+" type="(\w+)"/g)].map((m) => m[1]);
  assert.deepStrictEqual(types, ['friend', 'group']);
  // legacy/other values are normalised to "friend"
  const legacy = X.build({ conversations: [{ id: '1', type: 'direct', participants: [], messages: [] }] });
  assert.ok(legacy.includes('type="friend"'));
});

test('isoLocal includes the local UTC offset', () => {
  assert.match(X.isoLocal(Date.UTC(2026, 0, 1)), /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$/);
});
