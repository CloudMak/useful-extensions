import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emfm.cli import main  # noqa: E402
from emfm.filters import fold  # noqa: E402
from emfm.loader import ExportError, load, load_file  # noqa: E402

SAMPLE = os.path.join(ROOT, 'tests', 'fixtures', 'sample.xml')
NEWER = os.path.join(ROOT, 'tests', 'fixtures', 'newer.xml')


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class LoaderTest(unittest.TestCase):
    def test_load(self):
        ex = load_file(SAMPLE)
        self.assertEqual((ex.platform, ex.owner_name, len(ex.conversations), ex.message_count), ('zalo', 'Alex', 3, 7))
        m = ex.conversations[0].messages[1]
        self.assertEqual((m.sender_name, m.text, m.reply_to, m.quote_sender), ('Alex', 'Yes, two for Saturday & Sunday!', '1001', 'Lĩnh Trần'))
        self.assertEqual(ex.conversations[0].messages[0].sender_name, 'Lĩnh Trần')
        self.assertEqual(ex.conversations[2].messages[0].sender_name, 'Minh')
        self.assertFalse(ex.conversations[1].history_complete)

    def test_bad_file(self):
        with tempfile.NamedTemporaryFile('w', suffix='.xml', delete=False) as f:
            f.write('<html/>')
        with self.assertRaises(ExportError):
            load_file(f.name)
        code, _, err = run('info', f.name)
        self.assertEqual(code, 2)
        self.assertIn('not an smm-chat-export file', err)

    def test_merge(self):
        ex = load([SAMPLE, NEWER])
        anna = [c for c in ex.conversations if c.id == '300'][0]
        self.assertEqual([m.id for m in anna.messages], ['2001', '2002'])
        self.assertEqual(anna.title, 'Anna K')
        self.assertTrue(anna.history_complete)
        self.assertEqual(len(ex.conversations), 3)


class FilterTest(unittest.TestCase):
    def test_fold(self):
        self.assertEqual(fold('Lĩnh Trần Đỗ'), 'linh tran do')

    def test_chat_filter_ignores_accents(self):
        _, out, _ = run('read', SAMPLE, '--chat', 'linh', '--format', 'json')
        self.assertEqual({r['conversationId'] for r in json.loads(out)}, {'200'})

    def test_dates(self):
        _, out, _ = run('read', SAMPLE, '--since', '2026-11', '--format', 'json')
        self.assertEqual([r['messageId'] for r in json.loads(out)], ['1001', '1002', '1003', '1004'])
        _, out, _ = run('read', SAMPLE, '--until', '2025', '--format', 'json')
        self.assertEqual([r['messageId'] for r in json.loads(out)], ['2001'])
        code, _, err = run('read', SAMPLE, '--since', '18/11/2026')
        self.assertEqual(code, 2)

    def test_search_and_sender(self):
        _, out, _ = run('read', SAMPLE, '--search', 'SATURDAY', '--format', 'json')
        self.assertEqual([r['messageId'] for r in json.loads(out)], ['1002'])
        _, out, _ = run('read', SAMPLE, '--sender', 'friend', '--type', 'friend', '--format', 'json')
        self.assertEqual([r['messageId'] for r in json.loads(out)], ['1001', '2001'])


class MineTest(unittest.TestCase):
    def test_mine_text_only_by_default(self):
        _, out, _ = run('mine', SAMPLE, '--format', 'json')
        self.assertEqual([r['messageId'] for r in json.loads(out)], ['1002', '1004', '3002'])
        _, out, _ = run('mine', SAMPLE, '--include-media', '--format', 'json')
        self.assertEqual([r['messageId'] for r in json.loads(out)], ['1002', '1003', '1004', '3002'])

    def test_context(self):
        _, out, _ = run('mine', SAMPLE, '--context', '--type', 'friend', '--format', 'csv')
        lines = out.splitlines()
        self.assertTrue(lines[0].endswith('contextSender,contextTime,contextText'))
        self.assertIn('Did you get the tickets?', lines[1])
        _, out, _ = run('mine', SAMPLE, '--context', '--chat', 'board')
        self.assertIn('> Minh: Game night?', out)

    def test_lines(self):
        _, out, _ = run('mine', SAMPLE, '--format', 'lines')
        self.assertEqual(out, 'Yes, two for Saturday & Sunday!\nSee you / at 7\nI\'m in\n')

    def test_text(self):
        _, out, _ = run('mine', SAMPLE, '--chat', '200', '--context')
        self.assertEqual(out, '=== Lĩnh Trần · friend · 2 of my messages ===\n'
                              '  > Lĩnh Trần: Did you get the tickets?\n'
                              '- [↪ Lĩnh Trần: Did you get the tickets?] Yes, two for Saturday & Sunday!\n'
                              '- See you\n  at 7\n')
        _, out, _ = run('mine', SAMPLE, '--format', 'md')
        self.assertNotIn('2026', out)
        _, out, _ = run('read', SAMPLE, '--chat', '200')
        self.assertIn('2026-11-18 14:05  Alex: [↪ Lĩnh Trần: Did you get the tickets?] Yes, two for Saturday & Sunday!', out)
        self.assertIn('2026-11-18 14:07  Alex: See you\n                        at 7', out)

    def test_xml_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'mine.xml')
            run('mine', SAMPLE, '--format', 'xml', '--out', path)
            root = ET.parse(path).getroot()
            self.assertEqual(root.get('friendChats'), '1')
            self.assertEqual(root.get('groupChats'), '1')
            conv = root.find('conversation')
            self.assertEqual(conv.get('messageCount'), '2')
            self.assertEqual(load_file(path).conversations[0].messages[0].text, 'Yes, two for Saturday & Sunday!')

    def test_split(self):
        with tempfile.TemporaryDirectory() as d:
            run('mine', SAMPLE, '--split', d, '--format', 'md')
            self.assertEqual(sorted(os.listdir(d)), ['Board games_g400.md', 'Lĩnh Trần_200.md'])


class CommandsTest(unittest.TestCase):
    def test_info(self):
        _, out, _ = run('info', SAMPLE)
        self.assertIn('Chats:          3  (friend 2, group 1, empty 0)', out)
        self.assertIn('Messages:       7  (mine 4, my text 3)', out)

    def test_chats(self):
        _, out, _ = run('chats', SAMPLE, '--format', 'json', '--sort', 'title')
        self.assertEqual([r['title'] for r in json.loads(out)], ['Anna', 'Board games', 'Lĩnh Trần'])
        _, out, _ = run('chats', SAMPLE)
        self.assertIn('(incomplete)', out)
        self.assertIn('3 chats, 7 messages (4 mine)', out)

    def test_merge_command(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'all.xml')
            run('merge', SAMPLE, NEWER, '--out', path)
            ex = load_file(path)
            self.assertEqual(ex.message_count, 8)
            self.assertTrue(ex.exporter.startswith('ExportMessagesFileManager/'))


if __name__ == '__main__':
    unittest.main()
