"""The whole way of a question: people on computers of their own, a relay that runs here, and an assistant that is
replaced (no model is asked, and none has to be installed)."""
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, os.path.join(ROOT, 'relay'))
sys.path.insert(0, ROOT)
import server as relay_server  # noqa: E402
from coteam3 import models, relaybox, runner, tools  # noqa: E402
from coteam3.app import App  # noqa: E402


def fake_session(prompts):
    """Claude Code's session, as runner.claude would run it: it says how many questions it answered."""
    def run(model, prompt, cwd, server, tools, resume=''):
        prompts.append(prompt)
        n = len([line for line in prompt.split('\n') if line.startswith('「') and line.endswith('」')])     # one line per question that waits
        return {'text': '===回复===\n草稿：回答了 %d 个问题\n===拿不准===\n- 11-17 只有一处依据\n===用到的资料===\n- 无' % n,
                'denied': [], 'cost': None, 'seconds': 1.0, 'error': '', 'session': resume or 'session-%d' % len(prompts)}
    return run


def readable_ids(relay):
    """User ids that read like the address in a test: alex.chen@example.com is alex-chen-example-com. The relay makes
    random ones (u + ten letters); nothing in the app may count on either (test_ids.py runs with random ones)."""
    relay._new_id = lambda email: re.sub(r'[^a-z0-9]+', '-', email.lower()).strip('-')


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.prompts = []                       # what each person's Claude Code was asked, in order
        for patch in (mock.patch('coteam3.models.exe', side_effect=lambda tool: '/usr/bin/true' if tool == 'claude' else ''),
                      mock.patch.object(runner, 'claude', side_effect=fake_session(self.prompts))):
            patch.start()
            self.addCleanup(patch.stop)
        self.mail = relay_server.DevMail(quiet=True)
        self.relay = relay_server.Relay(os.path.join(self.tmp.name, 'relay.db'), self.mail, code_gap=0)
        readable_ids(self.relay)
        self.server = relay_server.serve(self.relay, port=0)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.relay.db.close)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.admin = None

    def code(self, email):
        return re.search(r'\b(\d{6})\b', [m for m in self.mail.sent if m['to'] == email and 'code' in m['subject']][-1]['text']).group(1)

    def computer(self, email, at=''):
        """A computer of its own for this person (at: a second one), not logged in yet."""
        base = os.path.join(self.tmp.name, email.split('@')[0] + at)
        os.makedirs(os.path.join(base, 'home'))
        app = App(os.path.join(base, 'state'), os.path.join(base, 'home'))
        app.kick = lambda: app._work(time.time())           # no background thread in tests
        app.aside = lambda fn: fn()
        app._allowed_here = lambda text: False              # never the system's dialog on the computer running the tests
        return app

    def login(self, app, email):
        self.assertEqual(app.login_start({'email': email, 'relay': self.url})[0], 200)
        return app.login_finish({'code': self.code(email)})

    def person(self, email, at=''):
        """Logged in on a computer of their own and in the team. The first one makes the team and is its admin; the
        others are invited by them and are in once they log in."""
        app = self.computer(email, at)
        if self.admin is None:
            self.assertEqual(self.login(app, email)[1], {'ok': True, 'team': None})
            status, out = app.create_team({'name': 'Release crew'})
            self.assertEqual(status, 200, out)
            self.admin = app
        else:
            if not at:
                self.assertEqual(self.admin.invite({'emails': [email]})[0], 200)
            status, out = self.login(app, email)
            self.assertEqual((status, out.get('ok')), (200, True), out)
        self.assertEqual(app.state()['stage'], 'in')
        return app

    def all(self, *people):
        for p in people:
            p.tick(time.time())


ALEX, MIA, SAM = 'alex.chen@example.com', 'mia.lin@example.com', 'sam.wu@example.com'


class Flow(Fixture):
    def test_ask_draft_confirm(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        self.assertEqual([(c['name'], c['online']) for c in alex.state()['colleagues']], [('Mia Lin', True), ('Alex Chen', True)])
        cid = alex.ask({'to': 'mia-lin-example-com', 'text': '下周的发布还按周四上线吗？'})[1]['id']
        self.assertEqual(alex.conv_view(cid)[1]['state'], 'sent')

        mia.tick(time.time())                   # her agent drafts; nothing of the draft leaves her computer
        view = mia.conv_view(cid)[1]
        self.assertEqual((view['draft']['text'], view['draft']['unsure']), ('草稿：回答了 1 个问题', ['11-17 只有一处依据']))
        self.assertIn('下周的发布还按周四上线吗？', self.prompts[0])
        self.assertIn('Alex Chen', self.prompts[0])
        self.assertEqual(mia.state()['need'], 1)
        alex.tick(time.time())
        seen = alex.conv_view(cid)[1]
        self.assertEqual((seen['state'], seen['draft'], [m['kind'] for m in seen['messages']]), ('drafted', None, ['q']))

        self.assertEqual(mia.confirm({'id': cid, 'kind': 'answered', 'text': '还是周四。压测周二出结果。'})[0], 200)
        alex.tick(time.time())
        seen = alex.conv_view(cid)[1]
        self.assertEqual(seen['state'], 'answered')
        self.assertEqual([(m['kind'], m['text'], m['by']) for m in seen['messages']],
                         [('q', '下周的发布还按周四上线吗？', 'Alex Chen'), ('a', '还是周四。压测周二出结果。', 'Mia Lin')])
        self.assertEqual(mia.state()['need'], 0)

    def test_the_relay_and_a_third_member_get_no_word_of_it(self):
        alex, mia, sam = self.person(ALEX), self.person(MIA), self.person(SAM)
        cid = alex.ask({'to': MIA, 'text': '压测结果出来了吗 XYZZY'})[1]['id']
        mia.tick(time.time())
        mia.confirm({'id': cid, 'kind': 'answered', 'text': '出来了 PLUGH'})
        self.all(alex, sam)
        kept = json.dumps([dict(r) for r in self.relay.rows('select path, body from files')], ensure_ascii=False)
        self.assertIn(cid, kept)                                    # who wrote to whom is there
        for word in ('XYZZY', 'PLUGH', '压测'):
            self.assertNotIn(word, kept)                            # what they wrote is not
        self.assertEqual(sam.state()['asked'] + sam.state()['incoming'], [])
        self.assertEqual(sam.box.find('conv/*/*.json'), [])         # not even the sealed files reach a third member
        self.assertEqual(sam.conv_view(cid)[0], 404)

    def test_declining_says_so_and_a_deleted_question_is_gone_for_both(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        cid = alex.ask({'to': MIA, 'text': '这个能今天给我吗？'})[1]['id']
        mia.tick(time.time())
        self.assertEqual(mia.confirm({'id': cid, 'kind': 'declined', 'text': '这个要问 Sam'})[0], 200)
        alex.tick(time.time())
        self.assertEqual(alex.conv_view(cid)[1]['state'], 'declined')
        ids = [m['id'] for m in alex.conv_view(cid)[1]['messages']]
        self.assertEqual(alex.delete({'ids': ids})[0], 200)
        mia.tick(time.time())
        self.assertEqual(mia.conv_view(cid)[1]['messages'], [])

    def test_the_mac_app_is_told_what_waits_and_what_came(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia)
        self.assertEqual(mia.badge(), {'stage': 'in', 'need': 0, 'events': [], 'last': 0})
        cid = alex.ask({'to': MIA, 'text': '周四上线吗？'})[1]['id']
        mia.tick(time.time())
        told = mia.handle('GET', 'badge', {'after': '0'}, None)[1]
        self.assertEqual((told['need'], [(e['kind'], e['who'], e['peer'], e['unsure']) for e in told['events']]),
                         (1, [('draft', 'Alex Chen', 'alex-chen-example-com', 1)]))
        self.assertEqual(mia.badge(after=told['last'])['events'], [])                # told once
        mia.confirm({'id': cid, 'kind': 'answered', 'text': '是'})
        self.assertEqual(mia.badge()['need'], 0)
        alex.tick(time.time())
        self.assertEqual([(e['kind'], e['who'], e['peer'], e['answer']) for e in alex.badge()['events']], [('answer', 'Mia Lin', 'mia-lin-example-com', 'answered')])
        alex.tick(time.time())
        self.assertEqual(len(alex.badge()['events']), 1)                             # not again at the next look
        new = self.person(ALEX, at='-new')                                           # on another computer what is there is old
        new.tick(time.time())
        self.assertEqual(new.badge()['events'], [])
        self.assertEqual(self.computer(SAM).badge()['stage'], 'login')

    def test_no_tool_on_this_computer_means_its_owner_writes_the_answer(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        cid = alex.ask({'to': MIA, 'text': '在吗？'})[1]['id']
        with mock.patch('coteam3.models.exe', return_value=''):
            mia.tick(time.time())
        draft = mia.conv_view(cid)[1]['draft']
        self.assertEqual((draft['text'], draft['working']), ('', False))
        self.assertIn('起草工具', draft['note'])
        self.assertEqual(mia.confirm({'id': cid, 'kind': 'answered', 'text': '在。'})[0], 200)


class Team(Fixture):
    def test_who_makes_the_team_is_its_admin_and_nobody_else_is(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia)
        self.assertTrue(alex.state()['admin'])
        self.assertFalse(mia.state()['admin'])
        self.assertEqual([(m['name'], m['role'], m['device']) for m in mia.state()['roster']['members']],
                         [('Alex Chen', 'admin', True), ('Mia Lin', 'member', True)])
        self.assertNotIn('invites', mia.state()['roster'])
        self.assertEqual(mia.invite({'emails': [SAM]})[0], 403)
        self.assertEqual(mia.set_rules({'banned_kinds': ['gmail']})[0], 403)
        self.assertEqual(mia.remove({'id': ALEX})[0], 403)

    def test_someone_who_was_not_invited_makes_a_team_of_their_own_or_none(self):
        self.person(ALEX)
        sam = self.computer(SAM)
        self.assertEqual(self.login(sam, SAM)[1], {'ok': True, 'team': None})
        self.assertEqual(sam.state()['stage'], 'team')
        self.assertEqual(sam.ask({'to': ALEX, 'text': 'x'})[0], 400)
        self.assertEqual(sam.handle('POST', 'ask', {}, {'to': ALEX, 'text': 'x'})[0], 409)

    def test_an_admin_who_lost_the_computer_logs_in_on_another_and_is_still_the_admin(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        cid = mia.ask({'to': ALEX, 'text': '发布群是哪个？'})[1]['id']        # asked while Alex still had the old one
        new = self.person(ALEX, at='-new')                                    # that one is lost: he logs in on another
        self.assertTrue(new.state()['admin'])
        self.assertEqual(new.invite({'emails': [SAM]})[0], 200)               # and does what an admin does
        mia.tick(time.time())
        new.tick(time.time())
        self.assertEqual(new.conv_view(cid)[1]['draft']['text'], '草稿：回答了 1 个问题')
        self.assertEqual(new.confirm({'id': cid, 'kind': 'answered', 'text': '#release'})[0], 200)
        mia.tick(time.time())
        self.assertEqual(mia.conv_view(cid)[1]['state'], 'answered')
        alex.tick(time.time())                                                # the old one, should it turn up again, stops
        self.assertEqual((alex.state()['stage'], alex.state()['elsewhere']), ('out', True))
        self.assertEqual(alex.handle('POST', 'ask', {}, {'to': MIA, 'text': 'x'})[0], 409)
        self.assertEqual(alex.claim({})[0], 200)                              # ...until its owner says it is this one again
        self.assertEqual(alex.state()['stage'], 'in')

    def test_on_another_computer_every_conversation_is_there(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        cid = alex.ask({'to': MIA, 'text': '发布群是哪个？'})[1]['id']
        mia.tick(time.time())
        mia.confirm({'id': cid, 'kind': 'answered', 'text': '#release'})
        alex.tick(time.time())
        back = mia.ask({'to': ALEX, 'text': '压测谁负责？'})[1]['id']        # and one that still waits for him
        new = self.person(ALEX, at='-new')                                    # he logs in on another computer; nothing is carried there
        self.assertEqual([(m['kind'], m['text'], m['by']) for m in new.conv_view(cid)[1]['messages']],
                         [('q', '发布群是哪个？', 'Alex Chen'), ('a', '#release', 'Mia Lin')])
        new.tick(time.time())                                                 # what waited for him is drafted here now
        self.assertEqual(new.conv_view(back)[1]['draft']['text'], '草稿：回答了 1 个问题')
        self.assertEqual(sorted(f for f in os.listdir(new.dir) if 'key' in f), [])     # and this computer holds no key
        again = self.person(MIA, at='-new')                                   # the same for someone who is no admin
        self.assertEqual([m['text'] for m in again.conv_view(cid)[1]['messages']], ['发布群是哪个？', '#release'])

    def test_an_admin_names_another_and_may_then_leave_the_role(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.assertEqual(alex.set_role({'id': ALEX, 'role': 'member'})[0], 409)        # the last one stays
        self.assertEqual(alex.set_role({'id': MIA, 'role': 'admin'})[0], 200)
        mia.tick(time.time())
        self.assertTrue(mia.state()['admin'])
        self.assertEqual(mia.set_role({'id': ALEX, 'role': 'member'})[0], 200)
        alex.tick(time.time())
        self.assertFalse(alex.state()['admin'])

    def test_someone_taken_out_is_out_and_the_admin_is_told_what_to_change(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        with mock.patch('coteam3.readers.Notion.call', return_value={}):
            self.assertEqual(alex.team_share({'what': 'notion', 'token': 'secret_abc'})[0], 200)
        mia.tick(time.time())
        self.assertEqual(mia._team().get('notion_token'), 'secret_abc')        # she has it: that is what sharing is
        status, out = alex.remove({'id': MIA})
        self.assertEqual((status, out['change']), (200, ['Notion 的集成密钥']))
        mia.tick(time.time())
        self.assertEqual((mia.state()['stage'], mia.state()['removed']), ('out', True))
        self.assertEqual(mia.handle('POST', 'ask', {}, {'to': ALEX, 'text': 'x'})[0], 409)
        self.assertEqual([m['name'] for m in alex.state()['roster']['members']], ['Alex Chen'])
        self.assertEqual(alex.ask({'to': MIA, 'text': 'x'})[0], 409)

    def test_a_rule_of_the_team_takes_a_kind_of_source_from_every_agent(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        mia._switch('claude', True)
        os.makedirs(os.path.join(mia.home, '.claude', 'projects', '-proj'))
        with open(os.path.join(mia.home, '.claude', 'projects', '-proj', 'a.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'type': 'user', 'timestamp': '2026-11-12T03:00:00.000Z', 'message': {'role': 'user', 'content': '发布计划'}}) + '\n')
        self.assertIn('search_sessions', [t['name'] for t in mia._reader().tools()])
        self.assertEqual(alex.set_rules({'banned_kinds': ['claude']})[0], 200)
        mia.tick(time.time())
        claude = next(s for s in mia.state()['readers'] if s['name'] == 'claude')
        self.assertEqual((claude['on'], claude['banned'], claude['hint']), (False, True, '团队规则不允许'))
        self.assertNotIn('search_sessions', [t['name'] for t in mia._reader().tools()])
        self.assertEqual(mia.set_reads({'name': 'claude', 'on': True})[0], 409)        # she cannot open what the team closed
        self.assertEqual(tools.Reader(mia.dir, mia.home).usable(), [])

    def test_the_page_gets_the_tools_with_their_models_and_what_happened_to_the_team(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        tools_ = {t['tool']: t for t in alex.state()['tools']}
        self.assertEqual(sorted(tools_), sorted(models.TOOLS))
        self.assertTrue(tools_['claude']['installed'] and tools_['claude']['models'])
        self.assertFalse(tools_['codex']['installed'])
        self.assertEqual(alex.set_tool({'tool': 'claude', 'model': tools_['claude']['models'][0]['id']})[0], 200)
        self.assertEqual(alex.state()['tool_model'], tools_['claude']['models'][0]['id'])
        self.assertEqual(alex.set_tool({'tool': 'codex', 'model': ''}), (200, {'ok': True, 'ready': False}))     # may be chosen, not installed
        self.assertEqual((alex.state()['tool_chosen'], alex.state()['tool']), ('codex', 'claude'))       # claude writes until it is
        self.assertEqual(alex.set_tool({'tool': 'nothing'})[0], 400)
        alex.set_role({'id': MIA, 'role': 'admin'})
        log = mia.handle('GET', 'log', {}, None)[1]['log']
        self.assertEqual([(r['what'], r['by'], r['whom']) for r in log if r['what'] in ('created', 'invited', 'joined', 'made_admin')],
                         [('made_admin', 'Alex Chen', 'Mia Lin'), ('joined', 'Mia Lin', ''), ('invited', 'Alex Chen', 'Mia Lin'), ('created', 'Alex Chen', '')])

    def test_logging_out_and_in_again_brings_everything_back(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        cid = alex.ask({'to': MIA, 'text': '在吗？'})[1]['id']
        self.assertEqual(alex.logout({})[0], 200)
        self.assertEqual(alex.state()['stage'], 'login')
        self.assertEqual(self.login(alex, ALEX)[1]['team'], alex.cfg['team'])
        self.assertEqual([m['text'] for m in alex.conv_view(cid)[1]['messages']], ['在吗？'])

    def test_where_codes_are_asked_for_a_team_is_started_with_one_and_colleagues_come_in_without(self):
        self.relay.need_code = True
        app = self.computer(ALEX)
        self.assertEqual(self.login(app, ALEX)[1], {'ok': True, 'team': None})
        self.assertEqual([app.state()[k] for k in ('stage', 'need_code')], ['team', True])
        self.assertIn('邀请码', app.create_team({'name': 'Release crew'})[1]['error'])
        self.assertIn('没有这个邀请码', app.create_team({'name': 'Release crew', 'code': 'ZZZZZ'})[1]['error'])
        code = self.relay.new_codes(1)[0]
        status, out = app.create_team({'name': 'Release crew', 'code': code.lower()})
        self.assertEqual(status, 200, out)
        self.assertEqual(app.state()['stage'], 'in')
        other = self.computer(SAM)
        self.login(other, SAM)
        self.assertIn('已经用过', other.create_team({'name': 'Another', 'code': code})[1]['error'])
        self.assertEqual(app.invite({'emails': [MIA]})[0], 200)
        mia = self.computer(MIA)
        self.assertEqual(self.login(mia, MIA)[1]['team'], app.cfg['team'])                # invited: in at once, no code asked
        self.assertEqual(self.relay.row('select app from accounts where email=?', ALEX)['app'], relaybox.__version__)

    def test_an_app_too_old_for_the_relay_says_so_instead_of_going_quiet(self):
        alex = self.person(ALEX)
        self.assertFalse(alex.state()['update'])
        self.relay.min_protocol, self.relay.app_url = 99, 'https://example.com/download'
        self.assertRaises(relaybox.Refused, alex.box.sync)
        self.assertEqual((alex.state()['update'], alex.state()['download']), (True, 'https://example.com/download'))      # where the relay says
        self.relay.min_protocol = relay_server.PROTOCOL
        alex.box.sync()
        self.assertEqual((alex.state()['update'], alex.state()['download']), (False, ''))

    def test_a_computer_started_again_in_no_team_asks_whether_a_code_is_needed(self):
        self.relay.need_code = True
        app = self.computer(SAM)
        self.login(app, SAM)
        app._mine_seen, app._mine_at = {}, 0                    # as after the app was quit and opened again
        self.relay.signup_url = 'https://example.com/codes'
        self.assertEqual((app.state()['need_code'], app.state()['signup']), (True, 'https://example.com/codes'))

    def test_without_an_address_and_without_an_official_relay_there_is_none_to_log_in_at(self):
        app = self.computer(SAM)
        with mock.patch.object(relaybox, 'OFFICIAL', ''), mock.patch.dict(os.environ):
            os.environ.pop('COTEAM3_RELAY', None)
            status, out = app.login_start({'email': SAM})
            self.assertEqual(status, 400)
            self.assertIn('服务器地址', out['error'])
            self.assertEqual((app.state()['stage'], app.state()['official']), ('login', False))

    def test_the_login_page_is_told_whether_this_computer_was_at_a_relay_of_its_own(self):
        app = self.computer(SAM)
        with mock.patch.object(relaybox, 'OFFICIAL', 'https://relay.example.org'), mock.patch.dict(os.environ):
            os.environ.pop('COTEAM3_RELAY', None)
            self.assertEqual([app.state()[k] for k in ('official', 'own', 'relay')], [True, False, ''])
            app.cfg['relay'] = 'https://relay.example.org'
            self.assertFalse(app.state()['own'])
            app.cfg['relay'] = 'http://10.0.0.5:8787'
            self.assertTrue(app.state()['own'])
            # the page shows no address: the official relay is meant, not the company's from before
            with mock.patch.object(relaybox.Client, 'start', lambda c, email: seen.append(c.url)):
                seen = []
                app.login_start({'email': SAM, 'official': True})
                app.login_start({'email': SAM})
                app.login_start({'email': SAM, 'relay': 'relay.other.example'})
            self.assertEqual(seen, ['https://relay.example.org', 'http://10.0.0.5:8787', 'https://relay.other.example'])


if __name__ == '__main__':
    unittest.main()
