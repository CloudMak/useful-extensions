/*
 * Platform-neutral chat export → XML (schema "smm-chat-export" v1.0).
 *
 * Shared by every SmmMessageExport exporter (Zalo now, Instagram etc. later):
 * an exporter only has to produce the plain-object model below and call
 * ChatExportXml.build(model).
 *
 * Model:
 * {
 *   platform: 'zalo', exporter: 'ZaloMessagesExport/1.0', exportedAt: Date|number,
 *   owner: { id, name },
 *   conversations: [{
 *     id, type: 'friend'|'group', title,   // friend = 1:1 chat with one person
 *     historyComplete: boolean, historyLimitedBefore?: Date|number,
 *     participants: [{ id, name, isMe? }],
 *     messages: [{
 *       id, senderId, isMe, time: Date|number, type,
 *       text?, replyTo?: { id, senderName?, text? },
 *       attachments?: [{ kind, name?, url? }], sourceType?
 *     }]
 *   }]
 * }
 *
 * Runs in the browser (window.ChatExportXml) and in Node (module.exports).
 */
(function (root) {
  'use strict';

  const SCHEMA_VERSION = '1.0';

  // Characters not allowed in XML 1.0 (control chars except tab/LF/CR, lone surrogates, U+FFFE/FFFF).
  const INVALID_XML_CHARS = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\uFFFE\uFFFF]|[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g;

  function clean(value) {
    return String(value).replace(INVALID_XML_CHARS, '');
  }

  function escText(value) {
    return clean(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  function escAttr(value) {
    return escText(value)
      .replace(/"/g, '&quot;')
      .replace(/\r/g, '&#13;')
      .replace(/\n/g, '&#10;')
      .replace(/\t/g, '&#9;');
  }

  /** ISO 8601 in the local time zone with offset, e.g. 2026-11-18T14:03:12+07:00. */
  function isoLocal(input) {
    const d = input instanceof Date ? input : new Date(Number(input));
    if (Number.isNaN(d.getTime())) return '';
    const pad = (n, w = 2) => String(Math.abs(n)).padStart(w, '0');
    const offMin = -d.getTimezoneOffset();
    const sign = offMin >= 0 ? '+' : '-';
    return (
      d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
      'T' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds()) +
      sign + pad(Math.trunc(offMin / 60)) + ':' + pad(offMin % 60)
    );
  }

  function attrs(obj) {
    return Object.entries(obj)
      .filter(([, v]) => v !== undefined && v !== null && v !== '')
      .map(([k, v]) => ` ${k}="${escAttr(v)}"`)
      .join('');
  }

  function toMs(t) {
    return t instanceof Date ? t.getTime() : Number(t);
  }

  function buildMessage(m, ind) {
    const head = attrs({
      id: m.id,
      sender: m.isMe ? 'me' : 'friend',
      senderId: m.senderId,
      time: isoLocal(m.time),
      type: m.type || 'text',
      replyTo: m.replyTo && m.replyTo.id,
      sourceType: m.sourceType,
    });
    const body = [];
    if (m.replyTo && (m.replyTo.text || m.replyTo.senderName)) {
      body.push(`${ind}  <quote${attrs({ senderName: m.replyTo.senderName })}>${escText(m.replyTo.text || '')}</quote>`);
    }
    if (m.text !== undefined && m.text !== null && m.text !== '') {
      body.push(`${ind}  <text>${escText(m.text)}</text>`);
    }
    for (const a of m.attachments || []) {
      body.push(`${ind}  <attachment${attrs({ kind: a.kind, name: a.name, url: a.url })}/>`);
    }
    if (!body.length) return `${ind}<message${head}/>`;
    return `${ind}<message${head}>\n${body.join('\n')}\n${ind}</message>`;
  }

  function buildConversation(c) {
    const messages = [...(c.messages || [])].sort((a, b) => toMs(a.time) - toMs(b.time));
    const times = messages.map((m) => toMs(m.time)).filter((t) => !Number.isNaN(t));
    const lines = [];
    lines.push(
      '  <conversation' +
        attrs({
          id: c.id,
          type: c.type === 'group' ? 'group' : 'friend',
          title: c.title,
          messageCount: messages.length,
          firstMessageAt: times.length ? isoLocal(Math.min(...times)) : undefined,
          lastMessageAt: times.length ? isoLocal(Math.max(...times)) : undefined,
          historyComplete: c.historyComplete ? 'true' : 'false',
          historyLimitedBefore: c.historyLimitedBefore ? isoLocal(c.historyLimitedBefore).slice(0, 10) : undefined,
        }) +
        '>'
    );
    lines.push('    <participants>');
    for (const p of c.participants || []) {
      lines.push(`      <participant${attrs({ id: p.id, name: p.name, isMe: p.isMe ? 'true' : undefined })}/>`);
    }
    lines.push('    </participants>');
    for (const m of messages) lines.push(buildMessage(m, '    '));
    lines.push('  </conversation>');
    return lines.join('\n');
  }

  function build(model) {
    // Friend (1:1) chats first, then group chats; original order kept within each.
    const all = model.conversations || [];
    const friends = all.filter((c) => c.type !== 'group');
    const groups = all.filter((c) => c.type === 'group');
    const out = ['<?xml version="1.0" encoding="UTF-8"?>'];
    out.push(
      '<chatExport' +
        attrs({
          schemaVersion: SCHEMA_VERSION,
          platform: model.platform,
          exportedAt: isoLocal(model.exportedAt || Date.now()),
          exporter: model.exporter,
          friendChats: friends.length,
          groupChats: groups.length,
        }) +
        '>'
    );
    if (model.owner) out.push(`  <owner${attrs({ id: model.owner.id, name: model.owner.name })}/>`);
    for (const c of friends.concat(groups)) out.push(buildConversation(c));
    out.push('</chatExport>');
    return out.join('\n') + '\n';
  }

  const api = { build, isoLocal, escText, escAttr, SCHEMA_VERSION };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ChatExportXml = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
