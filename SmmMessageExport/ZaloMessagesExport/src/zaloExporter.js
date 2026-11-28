/*
 * Zalo Web (chat.zalo.me) chat exporter.
 *
 * Injected into the page's MAIN world by the popup, because the message data
 * lives in React props on the DOM nodes (expando properties are invisible
 * to an isolated-world content script).
 *
 * How it works:
 *   1. Scroll the chat list (both the "Priority" and "Other" tabs) to collect
 *      every conversation id and title.
 *   2. Open each conversation, repeatedly scroll the message view to the top
 *      so Zalo loads older messages, and read each bubble's React `data` prop
 *      (Zalo's own message object: msgId, fromUid, toUid, dName, sendDttm,
 *      msgType, originMsgType, message, quote ...).
 *   3. Stop when no more messages load or when Zalo shows its
 *      "use Zalo PC to find messages before dd/mm/yyyy" banner
 *      (Zalo Web does not have older history).
 *   4. Normalise into the shared model and download it as XML
 *      (see chatExportXml.js / README.md).
 *
 * Requires window.ChatExportXml (chatExportXml.js) to be injected first.
 */
(function () {
  'use strict';

  // Re-injection replaces the previous copy, unless an export is in progress.
  if (window.__smmZaloExporter && window.__smmZaloExporter.running) return;

  const VERSION = '1.0.0';
  const EXPORTER = 'ZaloMessagesExport/' + VERSION;

  const SEL = {
    convList: '#conversationList',
    convRow: '#conversationList .msg-item',
    convRowClick: '.conv-item',
    convRowTitle: '.conv-item-title__name .truncate',
    tabFocus: '[data-translate-inner="STR_TAB_CONV_FOCUS"]',
    tabOther: '[data-translate-inner="STR_TAB_CONV_OTHER"]',
    msgScroller: '#messageViewContainer .transform-gpu',
    msgRoot: '#messageViewScroll',
    msgBubble: '#messageViewScroll .chat-message[id^="bb_msg_id_"]',
    headerTitle: '.header-title',
  };

  // originMsgType → normalised message type
  const TYPE_MAP = {
    webchat: 'text',
    'chat.photo': 'photo',
    'chat.sticker': 'sticker',
    'chat.gif': 'gif',
    'chat.doodle': 'drawing',
    'chat.voice': 'voice',
    'chat.video.msg': 'video',
    'chat.recommended': 'link',
    'chat.link': 'link',
    'chat.webcontent': 'webcontent',
    'share.file': 'file',
    'chat.location.new': 'location',
    'chat.undo': 'recalled',
    'chat.ecard': 'card',
    'group.poll': 'poll',
    'chat.todo': 'todo',
  };

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();

  // ---------- React helpers ----------

  function fiberData(el, test, maxDepth = 25) {
    if (!el) return null;
    const key = Object.keys(el).find((k) => k.startsWith('__reactFiber') || k.startsWith('__reactInternalInstance'));
    let f = key && el[key];
    for (let d = 0; f && d < maxDepth; d++, f = f.return) {
      const props = f.memoizedProps;
      if (props && typeof props === 'object') {
        for (const k of Object.keys(props)) {
          const v = props[k];
          if (v && typeof v === 'object' && test(v)) return v;
        }
      }
    }
    return null;
  }

  const isMessageObj = (v) => 'msgId' in v && 'sendDttm' in v && 'fromUid' in v;
  const isConvObj = (v) => 'userId' in v && 'numMsg' in v;

  // ---------- Owner ----------

  async function getOwner(opts) {
    let id = (opts && opts.ownerId) || '';
    if (!id) try {
      const dbs = await indexedDB.databases();
      const db = dbs.find((d) => /^zdb_\d+$/.test(d.name || ''));
      if (db) id = db.name.slice(4);
    } catch (e) {
      /* ignore */
    }
    const fromTitle = norm(document.title.replace(/^Zalo\s*([-–]\s*)?/i, ''));
    const name = (opts && opts.ownerName) || fromTitle || 'me';
    return { id: id || 'me', name };
  }

  // ---------- Conversation list ----------

  function listScroller() {
    const list = document.querySelector(SEL.convList);
    return list && list.parentElement;
  }

  async function switchTab(tab) {
    const el = document.querySelector(tab === 'other' ? SEL.tabOther : SEL.tabFocus);
    if (!el) return false;
    el.click();
    await sleep(1200);
    return true;
  }

  function readVisibleRows(into, tab) {
    document.querySelectorAll(SEL.convRow).forEach((row) => {
      const id = row.getAttribute('anim-data-id');
      if (!id || into.has(id) || !/^g?\d+$/.test(id)) return; // skips "stranger_box" folders etc.
      const conv = fiberData(row, isConvObj);
      into.set(id, {
        id,
        tab,
        isGroup: conv ? !!conv.isGroup : id.startsWith('g'),
        title: norm(row.querySelector(SEL.convRowTitle)?.textContent),
        unread: isRowUnread(row),
      });
    });
  }

  function isRowUnread(row) {
    const badge = row.querySelector('.z-noti-badge, .conv-unread, [class*="unread"]');
    return !!(badge && norm(badge.textContent));
  }

  async function collectConversations(tab, shouldStop) {
    await switchTab(tab);
    const sc = listScroller();
    const found = new Map();
    if (!sc) return [];
    sc.scrollTop = 0;
    await sleep(500);
    let idleAtBottom = 0;
    while (!shouldStop() && idleAtBottom < 3) {
      const before = found.size;
      readVisibleRows(found, tab);
      const atBottom = sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 2;
      if (atBottom) idleAtBottom = found.size === before ? idleAtBottom + 1 : 0;
      sc.scrollTop += Math.max(200, sc.clientHeight * 0.7);
      await sleep(atBottom ? 1000 : 400);
    }
    sc.scrollTop = 0;
    return [...found.values()];
  }

  async function openConversation(conv, shouldStop) {
    await switchTab(conv.tab);
    const sc = listScroller();
    if (!sc) return false;
    sc.scrollTop = 0;
    await sleep(400);
    for (let i = 0; i < 200 && !shouldStop(); i++) {
      const row = document.querySelector(`${SEL.convRow}[anim-data-id="${CSS.escape(conv.id)}"]`);
      if (row) {
        (row.querySelector(SEL.convRowClick) || row).click();
        // Wait until the header shows this chat.
        for (let t = 0; t < 30; t++) {
          await sleep(200);
          const header = norm(document.querySelector(SEL.headerTitle)?.textContent);
          if (conv.title && header.startsWith(conv.title.slice(0, 20))) break;
        }
        await sleep(800);
        return true;
      }
      const atBottom = sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 2;
      if (atBottom) return false;
      sc.scrollTop += Math.max(200, sc.clientHeight * 0.7);
      await sleep(350);
    }
    return false;
  }

  // ---------- Messages ----------

  function belongsTo(m, conv) {
    if (conv.isGroup) return m.toUid === conv.id;
    return m.fromUid === conv.id || m.toUid === conv.id;
  }

  // Bubbles already read; long chats keep thousands of them in the DOM, so skip the React walk for those.
  let seenBubbles = new WeakSet();

  function readVisibleMessages(into, conv) {
    document.querySelectorAll(SEL.msgBubble).forEach((el) => {
      if (seenBubbles.has(el)) return;
      const m = fiberData(el, isMessageObj);
      if (m) seenBubbles.add(el);
      if (!m || !belongsTo(m, conv)) return;
      const key = String(m.msgId || m.cliMsgId);
      if (!into.has(key)) into.set(key, { raw: m, isMeDom: el.classList.contains('me') });
    });
  }

  /** Returns a Date if Zalo shows its "messages before dd/mm/yyyy are only in Zalo PC" banner. */
  function findHistoryLimit() {
    const root = document.querySelector(SEL.msgRoot);
    if (!root) return null;
    for (const el of root.querySelectorAll('.flx-centralized, div, span')) {
      if (el.childElementCount > 4) continue;
      const t = el.textContent || '';
      if (t.length > 250 || !/Zalo PC/i.test(t)) continue;
      const m = t.match(/(\d{1,2})\/(\d{1,2})\/(\d{4})/);
      if (m) return new Date(Number(m[3]), Number(m[2]) - 1, Number(m[1]));
    }
    return null;
  }

  async function loadAllMessages(conv, opts, shouldStop, onProgress) {
    const collected = new Map();
    seenBubbles = new WeakSet();
    const sc = document.querySelector(SEL.msgScroller);
    let stalls = 0;
    let limit = null;
    let rounds = 0;
    readVisibleMessages(collected, conv);
    while (!shouldStop() && rounds < opts.maxRoundsPerChat) {
      rounds++;
      const before = collected.size;
      if (sc) {
        sc.scrollTop = 0;
        sc.dispatchEvent(new Event('scroll'));
      }
      // Continue as soon as Zalo has rendered an older page; wait at most scrollDelayMs.
      const domBefore = document.querySelectorAll(SEL.msgBubble).length;
      for (let waited = 0; waited < opts.scrollDelayMs; waited += 150) {
        await sleep(150);
        if (document.querySelectorAll(SEL.msgBubble).length !== domBefore) {
          await sleep(150);
          break;
        }
      }
      readVisibleMessages(collected, conv);
      limit = findHistoryLimit();
      stalls = collected.size === before ? stalls + 1 : 0;
      onProgress(collected.size);
      if (limit && stalls >= 1) break;
      if (stalls >= opts.stallRounds) break;
    }
    const complete = !limit && !shouldStop() && rounds < opts.maxRoundsPerChat;
    return { collected, historyComplete: complete, historyLimitedBefore: limit };
  }

  function parseQuote(q) {
    if (!q) return null;
    if (typeof q === 'string') {
      try {
        q = JSON.parse(q);
      } catch (e) {
        return null;
      }
    }
    if (!q || typeof q !== 'object') return null;
    const id = q.globalMsgId || q.cliMsgId;
    if (!id) return null;
    let text = typeof q.msg === 'string' ? q.msg : '';
    if (/^\s*[{[]/.test(text)) text = ''; // attachment payload, not text
    return {
      id: String(id),
      altIds: [q.globalMsgId, q.cliMsgId].filter(Boolean).map(String),
      senderName: q.fromD || undefined,
      text: text || undefined,
    };
  }

  function normalizeMessage(entry, conv, owner) {
    const m = entry.raw;
    const isMe = m.fromUid === '0' || m.fromUid === owner.id || (entry.isMeDom && !conv.isGroup && m.fromUid !== conv.id);
    const origin = m.originMsgType || '';
    const payload = m.message;
    let type = TYPE_MAP[origin] || (Array.isArray(payload) ? 'album' : m.msgType === 1 ? 'text' : 'other');
    if (Array.isArray(payload) && type === 'photo') type = 'album';

    let text;
    const attachments = [];
    const obj = payload && typeof payload === 'object' && !Array.isArray(payload) ? payload : null;

    if (typeof payload === 'string') {
      if (type === 'text' || type === 'other') text = payload;
    } else if (Array.isArray(payload)) {
      for (const item of payload) {
        const inner = item && (item.message || item.content || item);
        attachments.push({ kind: 'photo', name: (inner && typeof inner === 'object' && inner.fileName) || undefined });
        if (!text && inner && typeof inner === 'object' && typeof inner.title === 'string' && inner.title.trim()) text = inner.title;
      }
    } else if (obj) {
      const title = typeof obj.title === 'string' ? obj.title.trim() : '';
      switch (type) {
        case 'photo':
        case 'video':
        case 'gif':
          if (title) text = title;
          attachments.push({ kind: type });
          break;
        case 'link':
        case 'webcontent':
          if (title) text = title;
          attachments.push({ kind: 'link', url: obj.href || undefined });
          break;
        case 'file':
          attachments.push({ kind: 'file', name: title || undefined });
          break;
        case 'voice':
          attachments.push({ kind: 'voice' });
          break;
        case 'recalled':
        case 'sticker':
          break;
        default:
          if (title) text = title;
      }
    }

    const senderId = isMe ? owner.id : String(m.fromUid);
    const senderName = isMe ? owner.name : norm(m.dName) || (!conv.isGroup ? conv.title : undefined);

    return {
      id: String(m.msgId || m.cliMsgId),
      cliMsgId: m.cliMsgId ? String(m.cliMsgId) : undefined,
      senderId,
      senderName,
      isMe,
      time: Number(m.sendDttm) || Number(m.cliMsgId) || Number(m.localDttm),
      type,
      sourceType: type === 'other' ? origin || String(m.msgType) : undefined,
      text,
      replyTo: parseQuote(m.quote) || undefined,
      attachments,
    };
  }

  function buildConversation(conv, result, owner) {
    const messages = [...result.collected.values()].map((e) => normalizeMessage(e, conv, owner));
    // A quote may reference the original by globalMsgId or by cliMsgId; point replyTo at the exported id.
    const byAnyId = new Map();
    for (const m of messages) {
      byAnyId.set(m.id, m.id);
      if (m.cliMsgId) byAnyId.set(m.cliMsgId, m.id);
    }
    for (const m of messages) {
      if (!m.replyTo) continue;
      const hit = m.replyTo.altIds.map((x) => byAnyId.get(x)).find(Boolean);
      if (hit) m.replyTo.id = hit;
      delete m.replyTo.altIds;
    }
    const participants = new Map();
    participants.set(owner.id, { id: owner.id, name: owner.name, isMe: true });
    if (!conv.isGroup) participants.set(conv.id, { id: conv.id, name: conv.title });
    for (const m of messages) {
      if (!participants.has(m.senderId)) participants.set(m.senderId, { id: m.senderId, name: m.senderName });
      else if (!participants.get(m.senderId).name && m.senderName) participants.get(m.senderId).name = m.senderName;
    }
    return {
      id: conv.id,
      type: conv.isGroup ? 'group' : 'friend',
      title: conv.title,
      historyComplete: result.historyComplete,
      historyLimitedBefore: result.historyLimitedBefore || undefined,
      participants: [...participants.values()],
      messages,
    };
  }

  // ---------- UI overlay ----------

  function createPanel(onStop) {
    document.getElementById('smm-zalo-export-panel')?.remove();
    const panel = document.createElement('div');
    panel.id = 'smm-zalo-export-panel';
    Object.assign(panel.style, {
      position: 'fixed', top: '12px', right: '12px', zIndex: 2147483647, width: '320px',
      background: '#fff', color: '#081c36', border: '1px solid #d6dbe1', borderRadius: '10px',
      boxShadow: '0 6px 24px rgba(0,0,0,.18)', font: '13px/1.45 system-ui, sans-serif', padding: '12px 14px',
    });
    const title = document.createElement('div');
    title.textContent = 'ZaloMessagesExport';
    title.style.fontWeight = '600';
    const status = document.createElement('div');
    status.style.margin = '6px 0 10px';
    status.style.whiteSpace = 'pre-line';
    const btn = document.createElement('button');
    btn.textContent = 'Stop and download';
    Object.assign(btn.style, {
      border: '0', borderRadius: '6px', padding: '6px 12px', background: '#0068ff', color: '#fff', cursor: 'pointer',
    });
    btn.onclick = onStop;
    panel.append(title, status, btn);
    document.body.appendChild(panel);
    return {
      set(text) { status.textContent = text; state.status = text; },
      done(text) {
        status.textContent = text;
        btn.textContent = 'Close';
        btn.onclick = () => panel.remove();
      },
    };
  }

  function download(xml, filename) {
    const blob = new Blob([xml], { type: 'application/xml;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function stamp(d = new Date()) {
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`;
  }

  // ---------- Main ----------

  const state = { running: false, stop: false };

  const DEFAULTS = {
    includeGroups: false,
    includeOther: true,
    skipUnread: false,
    nameFilter: '',
    maxChats: 0, // 0 = all
    maxRoundsPerChat: 5000, // ~30-40 messages load per round
    ownerId: '', // optional override (Zalo PC has no zdb_<id> IndexedDB)
    ownerName: '',
    scrollDelayMs: 1500,
    stallRounds: 4,
    noDownload: false, // testing: keep the XML in window.__smmZaloLastXml only
  };

  async function start(userOpts) {
    if (state.running) return { ok: false, error: 'Export already running' };
    if (!window.ChatExportXml) return { ok: false, error: 'chatExportXml.js not loaded' };
    const opts = { ...DEFAULTS, ...(userOpts || {}) };
    state.running = true;
    state.stop = false;
    state.result = null;
    const shouldStop = () => state.stop;
    const panel = createPanel(() => { state.stop = true; panel.set('Stopping…'); });
    const owner = await getOwner(opts);
    const conversations = [];
    const skipped = [];

    try {
      panel.set('Collecting chat list…');
      let convs = await collectConversations('focus', shouldStop);
      if (opts.includeOther && !shouldStop()) {
        const other = await collectConversations('other', shouldStop);
        convs = convs.concat(other.filter((o) => !convs.some((c) => c.id === o.id)));
      }
      if (!opts.includeGroups) convs = convs.filter((c) => !c.isGroup);
      if (opts.nameFilter) {
        const f = opts.nameFilter.toLowerCase();
        convs = convs.filter((c) => c.title.toLowerCase().includes(f));
      }
      if (opts.skipUnread) {
        convs.filter((c) => c.unread).forEach((c) => skipped.push(c.title + ' (unread)'));
        convs = convs.filter((c) => !c.unread);
      }
      if (opts.maxChats > 0) convs = convs.slice(0, opts.maxChats);

      for (let i = 0; i < convs.length && !shouldStop(); i++) {
        const conv = convs[i];
        const head = `Chat ${i + 1}/${convs.length}: ${conv.title}`;
        panel.set(head + '\nOpening…');
        if (!(await openConversation(conv, shouldStop))) {
          skipped.push(conv.title + ' (could not open)');
          continue;
        }
        const result = await loadAllMessages(conv, opts, shouldStop, (n) =>
          panel.set(`${head}\n${n} messages loaded…\nDone so far: ${conversations.length} chats`)
        );
        conversations.push(buildConversation(conv, result, owner));
      }
    } catch (e) {
      console.error('[smm-zalo-export]', e);
      skipped.push('error: ' + (e && e.message));
    }

    const xml = window.ChatExportXml.build({
      platform: 'zalo',
      exporter: EXPORTER,
      exportedAt: Date.now(),
      owner,
      conversations,
    });
    const filename = `zalo-chats-${stamp()}.xml`;
    window.__smmZaloLastXml = xml;
    if (!opts.noDownload) download(xml, filename);
    const total = conversations.reduce((s, c) => s + c.messages.length, 0);
    const limited = conversations.filter((c) => !c.historyComplete).length;
    panel.done(
      `${state.stop ? 'Stopped. ' : ''}Saved ${filename}\n${conversations.length} chats, ${total} messages.` +
        (limited ? `\n${limited} chats are cut off by Zalo Web's history limit.` : '') +
        (skipped.length ? `\nSkipped: ${skipped.join(', ')}` : '')
    );
    state.running = false;
    state.result = { ok: true, filename, chats: conversations.length, messages: total, skipped };
    return state.result;
  }

  window.__smmZaloExporter = {
    version: VERSION,
    start,
    stop() { state.stop = true; },
    get running() { return state.running; },
    get status() { return state.status || ''; },
    get result() { return state.result || null; },
    // exposed for debugging/tests
    _internal: { normalizeMessage, buildConversation, parseQuote, collectConversations, findHistoryLimit },
  };
})();
