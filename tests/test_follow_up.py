"""Asking on before the answer came: each question gets its own draft and its own answer, one after the other, in the
one session that answers this colleague. The agent takes LIMIT questions at most at a time from everyone together,
writes AT_ONCE drafts at most at a time, and what it was told for one colleague is never found for another."""
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_flow import ALEX, MIA, SAM, Fixture  # noqa: E402
from coteam3 import app as app_module, readers, runner, talk  # noqa: E402
from coteam3.app import App  # noqa: E402
import run  # noqa: E402

SURE = '===回复===\n%s\n===拿不准===\n- 无\n===用到的资料===\n- 无'
LEE, KIM = 'lee.ho@example.com', 'kim.ra@example.com'


class FollowUp(Fixture):
    def setUp(self):
        super().setUp()
        self.calls, self.lost, self.slow = [], False, 0          # lost: the session cannot be gone on in
        self.live, self.most, self.lock = 0, 0, threading.Lock()

        def run_(model, prompt, cwd, server, tools, resume=''):
            with self.lock:
                call = {'prompt': prompt, 'cwd': cwd, 'resume': resume, 'start': time.time()}
                self.calls.append(call)
                self.live += 1
                self.most = max(self.most, self.live)
                n = len(self.calls)
            try:
                if self.slow:
                    time.sleep(self.slow)
                if resume and self.lost:
                    return {'text': '', 'denied': [], 'cost': None, 'seconds': 1.0, 'error': 'No conversation found', 'session': ''}
                return {'text': SURE % ('回答 %d' % n), 'denied': [], 'cost': None, 'seconds': 1.0, 'error': '',
                        'session': resume or 'S-%d' % n}
            finally:
                with self.lock:
                    self.live -= 1
                    call['end'] = time.time()
        patch = mock.patch.object(runner, 'claude', side_effect=run_)
        patch.start()
        self.addCleanup(patch.stop)

    def two(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        return alex, mia

    def zones(self, mia):
        return mia.thread_view(ALEX)[1]['zones']

    def answer(self, alex, mia, cid, text, i=0):
        z = self.zones(mia)[i]
        self.assertEqual(mia.confirm({'id': cid, 'q': z['q'], 'kind': 'answered', 'text': text})[0], 200)
        alex.tick(time.time())

    # ---- one session for one colleague, a draft for each question ----
    def test_a_follow_up_goes_on_in_the_same_session_and_gets_its_own_draft(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        mia.tick(time.time())
        self.assertEqual(alex.follow({'id': cid, 'text': '压测谁负责？'})[0], 200)
        mia.tick(time.time())
        first, second = self.calls
        self.assertEqual((first['resume'], second['resume']), ('', 'S-1'))
        self.assertEqual(first['cwd'], second['cwd'])
        self.assertTrue(first['cwd'].endswith(os.path.join('sessions', talk.slug(ALEX), 'workspace')))
        self.assertIn('又问了我一个问题', second['prompt'])
        self.assertNotIn('下周还按周四上线吗？', second['prompt'])         # the session has it: not said again
        self.assertIn('只回答这一个问题', second['prompt'])
        zones = self.zones(mia)
        self.assertEqual([(z['questions'], z['draft']['text']) for z in zones], [(['下周还按周四上线吗？'], '回答 1'), (['压测谁负责？'], '回答 2')])
        self.assertEqual(mia.state()['need'], 2)
        self.answer(alex, mia, cid, '压测是 Sam。', i=1)              # the second one first: each on its own
        msgs = alex.conv_view(cid)[1]['messages']
        self.assertEqual([(m['kind'], m.get('waiting'), m.get('progress')) for m in msgs if m['kind'] == 'q'],
                         [('q', True, 'drafted'), ('q', False, '')])
        self.assertEqual([(m['text'], len(m['covers'])) for m in msgs if m['kind'] == 'a'], [('压测是 Sam。', 1)])

    def test_what_became_of_a_draft_is_said_once_in_the_session(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        mia.tick(time.time())
        self.answer(alex, mia, cid, '周四，我改过的。')
        alex.follow({'id': cid, 'text': '压测谁负责？'})
        mia.tick(time.time())
        self.assertIn('我改过之后发出的是：周四，我改过的。', self.calls[-1]['prompt'])
        self.answer(alex, mia, cid, '回答 2')
        alex.follow({'id': cid, 'text': '回滚怎么做？'})
        mia.tick(time.time())
        self.assertIn('你的草稿我原样发出了', self.calls[-1]['prompt'])
        self.assertNotIn('我改过之后', self.calls[-1]['prompt'])
        self.assertEqual({c['resume'] for c in self.calls[1:]}, {'S-1'})

    def test_a_session_that_cannot_go_on_starts_anew_with_the_last_rounds_and_the_description(self):
        alex, mia = self.two()
        self.assertEqual(mia.set_about({'with': ALEX, 'text': '新人，回答要细'})[0], 200)
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        mia.tick(time.time())
        self.assertIn('新人，回答要细', self.calls[0]['prompt'])
        self.answer(alex, mia, cid, '周四。')
        self.lost = True
        alex.follow({'id': cid, 'text': '压测谁负责？'})
        mia.tick(time.time())
        tried, anew = self.calls[-2:]
        self.assertEqual((tried['resume'], anew['resume']), ('S-1', ''))
        self.assertIn('我们这段对话最近的 1 轮', anew['prompt'])
        self.assertIn('第 1 轮 答：周四。', anew['prompt'])
        self.assertIn('新人，回答要细', anew['prompt'])
        self.assertEqual(mia.kept.record(ALEX)['id'], 'S-3')
        self.lost = False
        self.answer(alex, mia, cid, '回答 3')
        alex.follow({'id': cid, 'text': '回滚怎么做？'})
        mia.tick(time.time())
        self.assertEqual(self.calls[-1]['resume'], 'S-3')               # and goes on in the new one from then on

    def test_another_assistant_starts_a_new_session(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        mia.tick(time.time())
        self.answer(alex, mia, cid, '周四。')
        mia.kept.save(ALEX, dict(mia.kept.record(ALEX), tool='codex'))      # the session was Codex's
        alex.follow({'id': cid, 'text': '压测谁负责？'})
        mia.tick(time.time())
        self.assertEqual(self.calls[-1]['resume'], '')
        self.assertIn('第 1 轮 问：下周还按周四上线吗？', self.calls[-1]['prompt'])

    def test_what_was_deleted_is_not_in_the_rounds_a_new_session_gets(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '旧密码是多少？'})[1]['id']
        mia.tick(time.time())
        self.answer(alex, mia, cid, '旧的是 abc。')
        q1 = [m['id'] for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'q'][0]
        self.assertEqual(alex.delete({'ids': [q1]})[0], 200)
        mia.tick(time.time())
        self.lost = True
        alex.follow({'id': cid, 'text': '压测谁负责？'})
        mia.tick(time.time())
        self.assertNotIn('旧密码', self.calls[-1]['prompt'])
        self.assertNotIn('abc', self.calls[-1]['prompt'])

    def test_the_description_stays_on_this_computer(self):
        alex, mia = self.two()
        self.assertEqual(mia.set_about({'with': ALEX, 'text': '新人，回答要细'}), (200, {'ok': True, 'about': '新人，回答要细'}))
        self.assertEqual(mia.thread_view(ALEX)[1]['about'], '新人，回答要细')
        self.assertEqual(alex.thread_view(MIA)[1]['about'], '')
        self.assertEqual(mia.set_about({'with': MIA, 'text': 'x'})[0], 400)          # not oneself
        self.assertEqual(mia.set_about({'with': 'nobody@example.com', 'text': 'x'})[0], 400)
        mia.tick(time.time())
        alex.tick(time.time())
        for app in (alex, mia):
            for root, _, files in os.walk(os.path.join(app.dir, 'box')):
                for f in files:
                    with open(os.path.join(root, f), encoding='utf-8', errors='replace') as fh:
                        self.assertNotIn('回答要细', fh.read())
        with open(os.path.join(self.tmp.name, 'relay.db'), 'rb') as f:
            self.assertNotIn('回答要细'.encode('utf-8'), f.read())
        self.assertEqual(mia.set_about({'with': ALEX, 'text': ''})[1]['about'], '')
        self.assertEqual(mia.kept.about(ALEX), '')

    # ---- how many at a time ----
    def test_a_full_agent_takes_no_more_from_anyone_until_it_has_fewer(self):
        alex, mia = self.two()
        sam = self.person(SAM)
        self.all(alex, mia, sam, alex)
        real = mia._work
        mia._work = lambda now, only=None: None             # busy elsewhere: nothing is drafted yet
        cid = alex.ask({'to': MIA, 'text': '一'})[1]['id']
        for text in ('二', '三'):
            self.assertEqual(alex.follow({'id': cid, 'text': text})[0], 200)
        status, out = alex.follow({'id': cid, 'text': '四'})
        self.assertEqual((status, out.get('full')), (409, True))
        self.assertIn('手上已经有 3 个问题', out['error'])
        self.assertTrue(alex.thread_view(MIA)[1]['full'])
        mia.tick(time.time())
        mia._said_load()                                   # her card says 3
        sam.tick(time.time())
        self.assertEqual(sam.ask({'to': MIA, 'text': '我也问一个'})[0], 409)       # everyone together
        self.assertEqual(alex.ask({'to': ALEX, 'text': '问自己不限'})[0], 200)
        with mock.patch('coteam3.app.HERE', -1):             # not here: the questions wait for her, however many
            self.assertEqual(sam.ask({'to': MIA, 'text': '她不在时可以问'})[0], 200)
        mia._work = real
        mia.tick(time.time())                              # all drafted: none on hand
        sam.tick(time.time())
        alex.tick(time.time())
        self.assertEqual(mia._load_now(), 0)
        self.assertFalse(alex.thread_view(MIA)[1]['full'])
        self.assertEqual(sam.ask({'to': MIA, 'text': '现在可以了'})[0], 200)

    def test_several_colleagues_at_once_and_one_colleagues_questions_in_turn(self):
        """A team on this relay has three people, so: Alex (two questions), Sam, and Mia asking herself, with two
        drafts at a time instead of three."""
        alex, mia = self.two()
        sam = self.person(SAM)
        self.all(alex, mia, sam, alex, sam)
        self.assertEqual(app_module.AT_ONCE, 3)
        cid = alex.ask({'to': MIA, 'text': 'Alex 一'})[1]['id']
        alex.follow({'id': cid, 'text': 'Alex 二'})
        self.assertEqual(sam.ask({'to': MIA, 'text': 'Sam 问一个'})[0], 200)
        mia._work = lambda now, only=None: None
        self.assertEqual(mia.ask({'to': MIA, 'text': '问自己'})[0], 200)
        del mia._work
        self.slow = 0.3
        with mock.patch.object(app_module, 'AT_ONCE', 2):
            mia.tick(time.time())
        self.assertEqual((len(self.calls), self.most), (4, 2))
        mine = sorted((c for c in self.calls if c['cwd'].endswith(os.path.join(talk.slug(ALEX), 'workspace'))), key=lambda c: c['start'])
        self.assertEqual(len(mine), 2)
        self.assertGreaterEqual(mine[1]['start'], mine[0]['end'])          # one after the other


class Materials(unittest.TestCase):
    """What the agent was told for a colleague, in the sessions it runs, is never one of the materials it searches."""
    WORD = 'Kiwi42'

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home, self.own = os.path.join(t.name, 'home'), os.path.join(t.name, '.coteam3', 'sessions')
        self.ws = os.path.join(self.own, 'alex-chen-example-com', 'workspace')
        self.env = {'home': self.home, 'own': self.own}

    def put(self, *parts, lines):
        path = os.path.join(self.home, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            for line in lines:
                f.write((json.dumps(line, ensure_ascii=False) if not isinstance(line, str) else line) + '\n')

    def said(self):
        return {'type': 'user', 'message': {'role': 'user', 'content': '%s 是什么时候定的？' % self.WORD}}

    def test_claude_code(self):
        self.put('.claude', 'projects', re.sub(r'[^A-Za-z0-9]', '-', self.ws), 'a.jsonl', lines=[self.said()])
        self.put('.claude', 'projects', '-Users-me-work', 'b.jsonl', lines=[self.said()])
        hits = readers.ClaudeSessions(self.env).search([self.WORD], 0)
        self.assertEqual([h['title'] for h in hits], ['Claude 会话 · Users-me-work'])

    def test_through_a_link_as_on_a_mac(self):
        """/var is a link to /private/var on a Mac, and the assistant names the real path."""
        real = os.path.join(os.path.dirname(self.home), 'real')
        os.makedirs(os.path.join(real, 'sessions'))
        os.symlink(real, os.path.join(os.path.dirname(self.home), 'link'))
        env = {'home': self.home, 'own': os.path.join(os.path.dirname(self.home), 'link', 'sessions')}
        ws = os.path.realpath(os.path.join(env['own'], 'alex', 'workspace'))
        self.put('.claude', 'projects', re.sub(r'[^A-Za-z0-9]', '-', ws), 'a.jsonl', lines=[self.said()])
        self.assertEqual(readers.ClaudeSessions(env).search([self.WORD], 0), [])

    def test_codex(self):
        self.put('.codex', 'sessions', '2026', '12', '15', 'r1.jsonl', lines=[{'type': 'session_meta', 'payload': {'cwd': self.ws}}, self.said()])
        self.put('.codex', 'sessions', '2026', '12', '15', 'r2.jsonl', lines=[{'type': 'session_meta', 'payload': {'cwd': '/Users/me/work'}}, self.said()])
        self.assertEqual(len(readers.CodexSessions(self.env).search([self.WORD], 0)), 1)
        self.assertEqual(len(readers.CodexSessions({'home': self.home}).search([self.WORD], 0)), 2)      # (without it: both)

    def test_cursor(self):
        flat = '-'.join(filter(None, re.split(r'[^A-Za-z0-9]', self.ws)))
        self.put('.cursor', 'projects', flat, 'agent-transcripts', 'x', 'x.jsonl', lines=[self.said()])
        self.put('.cursor', 'projects', 'Users-me-work', 'agent-transcripts', 'y', 'y.jsonl', lines=[self.said()])
        self.assertEqual([h['title'] for h in readers.CursorSessions(self.env).search([self.WORD], 0)], ['Cursor 会话 · Users-me-work'])

    def test_memory(self):
        path = os.path.join(self.home, '.claude', 'projects', re.sub(r'[^A-Za-z0-9]', '-', self.ws), 'memory', 'm.md')
        os.makedirs(os.path.dirname(path))
        with open(path, 'w') as f:
            f.write(self.WORD)
        self.assertEqual(readers.Memory(self.env).files(), [])


class Kept(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t.name

    def test_drafts_kept_the_old_way_stay(self):
        folder = os.path.join(self.tmp, 'state')
        os.makedirs(folder)
        with open(os.path.join(folder, 'local.json'), 'w') as f:
            json.dump({'drafts': {'p-a--b': {'covers': ['q1', 'q2'], 'text': '两个一起答'}, 'p-a--c': {'covers': ['q3'], 'working': True}},
                       'hits': {'p-a--b': [{'title': 't'}]}, 'redo': {'p-a--b': {'text': '', 'ask': '短一点'}}}, f)
        app = App(folder, os.path.join(self.tmp, 'home'))
        self.assertEqual(app.local['drafts'], {'q1': {'covers': ['q1', 'q2'], 'text': '两个一起答', 'conv': 'p-a--b'}})
        self.assertEqual((app.local['hits'], app.local['redo']), ({'q1': [{'title': 't'}]}, {}))

    def test_the_folder_moves_once(self):
        old, new = os.path.join(self.tmp, 'Application Support', 'Co Team 3'), os.path.join(self.tmp, '.coteam3')
        os.makedirs(os.path.join(old, 'box'))
        with open(os.path.join(old, 'local.json'), 'w') as f:
            f.write('{}')
        with mock.patch.object(run, 'old_folder', return_value=old), mock.patch.object(run, 'data_folder', return_value=new):
            self.assertFalse(run.move_old(os.path.join(self.tmp, 'elsewhere')))       # a folder somebody named: nothing
            self.assertTrue(run.move_old(new))
            self.assertFalse(run.move_old(new))                                        # once
        self.assertEqual((os.path.exists(old), sorted(os.listdir(new))), (False, ['box', 'local.json']))


if __name__ == '__main__':
    unittest.main()
