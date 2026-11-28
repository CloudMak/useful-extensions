'use strict';

const $ = (id) => document.getElementById(id);

async function activeZaloTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab && tab.url && tab.url.startsWith('https://chat.zalo.me/') ? tab : null;
}

async function init() {
  const tab = await activeZaloTab();
  if (!tab) {
    $('not-zalo').hidden = false;
    $('form').hidden = true;
    return;
  }

  $('form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const opts = {
      includeGroups: $('includeGroups').checked,
      includeOther: $('includeOther').checked,
      skipUnread: $('skipUnread').checked,
      nameFilter: $('nameFilter').value.trim(),
      maxChats: Math.max(0, parseInt($('maxChats').value, 10) || 0),
    };
    $('start').disabled = true;
    try {
      await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        world: 'MAIN',
        files: ['src/chatExportXml.js', 'src/zaloExporter.js'],
      });
      // Fire and forget: the export runs in the page and shows its own progress panel.
      chrome.scripting.executeScript({
        target: { tabId: tab.id },
        world: 'MAIN',
        func: (o) => { window.__smmZaloExporter.start(o); },
        args: [opts],
      });
      $('status').textContent = 'Export started. Watch the progress panel on the Zalo page — you can close this popup.';
    } catch (err) {
      $('status').textContent = 'Could not start: ' + err.message;
      $('start').disabled = false;
    }
  });
}

init();
