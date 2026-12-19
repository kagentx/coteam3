"""How Co Team 3 is used, as a computer tells its relay. The relay counts the people who used the Mac app's window on a
day: the page in that window says it is there (?w=mac), and the core says so with its requests for a while after
(X-Coteam3-Window). What happens (a question, a draft, an answer, a setting) is written down here and sent with the
next look, never with a text in it (coteam3/usage.py, relay/server.py EVENTS)."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flow import ALEX, MIA, Fixture  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'relay'))
import server as relay_server  # noqa: E402
from coteam3 import app as app_module, models, relaybox, tools  # noqa: E402


class WindowSaid(Fixture):
    def ends(self):
        return sorted(r['kind'] for r in self.relay.rows('select kind from active_ends where email=?', ALEX))

    def test_the_window_is_said_while_it_is_looked_at(self):
        alex = self.person(ALEX)
        self.assertEqual(alex._window(), '')
        self.assertEqual(alex.handle('GET', 'state', {}, {})[0], 200)       # a page in a browser on this computer: not the app
        self.assertEqual(alex._window(), '')
        alex.client.me()
        self.assertEqual(self.ends(), ['agent'])
        self.assertEqual(alex.handle('GET', 'state', {'w': 'mac'}, {})[0], 200)
        self.assertEqual(alex._window(), 'mac')
        alex.client.me()
        self.assertEqual(self.ends(), ['agent', 'mac'])
        later = time.time() + app_module.IN_WINDOW + 1                       # nobody looked at the window since
        with mock.patch.object(app_module.time, 'time', return_value=later):
            self.assertEqual(alex._window(), '')

    def test_the_page_in_the_app_says_it_is_there(self):
        with open(os.path.join(os.path.dirname(app_module.__file__), 'static', 'index.html'), encoding='utf-8') as f:
            self.assertIn("get(SHELL ? 'state?w=mac' : 'state')", f.read())


class Written(Fixture):
    def kept(self):
        return [(r['name'], json.loads(r['props'])) for r in self.relay.rows('select name, props from events order by n')]

    def test_a_question_its_draft_and_its_answer_reach_the_relay_without_a_word_of_them(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        cid = alex.ask({'to': 'mia-lin-example-com', 'text': '周四上线吗？'})[1]['id']
        alex.box.sync()
        mia.tick(time.time())                    # her agent drafts
        view = mia.conv_view(cid)[1]
        self.assertEqual(mia.confirm({'id': cid, 'q': view['draft']['q'], 'text': view['draft']['text'] + '就这样。'})[0], 200)
        with open(mia.usage.path, encoding='utf-8') as f:
            waiting = f.read()
        self.assertNotIn('周四', waiting)
        self.assertNotIn('草稿', waiting)
        alex.tick(time.time())
        mia.tick(time.time())
        got = self.kept()
        self.assertEqual(got[0], ('ask', {'to': 'colleague', 'more': False, 'quote': False, 'via': 'mac'}))
        names = [n for n, _ in got]
        self.assertEqual(sorted(names), ['answer_sent', 'ask', 'draft_done'])
        done = dict(got)['draft_done']
        self.assertEqual((done['tool'], done['result'], done['again'], done['held']), ('claude', 'ok', False, 'confirm'))   # she confirms every answer
        self.assertIsInstance(done['unsure'], int)
        sent = dict(got)['answer_sent']
        self.assertEqual((sent['how'], sent['to_self'], sent['via']), ('edited', False, 'mac'))
        self.assertGreaterEqual(sent['total_s'], sent['wait_s'])
        self.assertEqual(mia.usage.first(), ([], 0))                               # sent: nothing waits
        self.assertEqual(self.relay.admin_status()['events_dropped'], 0)

    def test_settings_are_written_down_when_they_change(self):
        alex = self.person(ALEX)
        alex.set_confirm_first({'on': True})                                       # it was on: nothing changed
        alex.set_confirm_first({'on': False})
        alex.set_tool({'tool': 'codex'})
        alex.set_tool({'tool': 'codex', 'model': 'gpt-5'})                         # only the model: not a change of tool
        self.assertEqual([e['name'] for e in alex.usage.first()[0]], ['set_confirm', 'set_tool'])

    def test_switched_off_here_nothing_is_written_down_and_the_relay_keeps_it_for_every_computer(self):
        alex = self.person(ALEX)
        alex.set_confirm_first({'on': False})
        self.assertEqual(alex.handle('POST', 'usage', {}, {'on': False}), (200, {'ok': True, 'usage': False}))
        self.assertEqual(alex.usage.first(), ([], 0))                              # what waited is thrown away
        self.assertFalse(alex.state()['usage'])
        alex.set_confirm_first({'on': True})
        self.assertEqual(alex.usage.first(), ([], 0))
        alex.handle('GET', 'state', {'w': 'mac'}, {})
        self.assertEqual(alex._window(), '')                                        # nor the Mac app's window
        other = self.computer(ALEX, at='-2')                                         # another computer of his learns it as it logs in
        self.login(other, ALEX)
        self.assertFalse(other.usage_on())
        alex.handle('POST', 'usage', {}, {'on': True})
        other._usage_at = 0
        other.tick(time.time())                                                     # and that it is on again, at its next look
        self.assertTrue(other.usage_on())

    def test_the_relay_takes_every_kind_of_tool_and_reading_there_is(self):
        self.assertEqual(set(models.TOOLS) - set(relay_server.TOOLS), set())
        self.assertEqual(set(tools.NAMES) - set(relay_server.READS), set())


class FirstStart(Fixture):
    def installs(self):
        return [(r['by'], r['user']) for r in self.relay.rows('select by, user from installs')]

    def test_a_new_computer_says_it_once_it_is_logged_in_and_to_that_relay(self):
        mac = self.computer(ALEX)
        mac.cfg['relay'] = self.url                                                 # the relay it would log in at
        self.assertFalse(mac.hello('app'))                                          # nobody logged in: nothing is said
        self.assertEqual(self.installs(), [])
        self.login(mac, ALEX)                                                       # the login says it, by itself
        mac._hello_thread.join(10)
        self.assertEqual(self.installs(), [('app', '')])
        self.assertFalse(mac.hello('app'))                                          # once
        mac.client.me()
        self.assertEqual(self.installs(), [('app', ALEX)])

    def test_a_computer_that_is_never_logged_in_tells_nobody(self):
        mac = self.computer(ALEX)
        with mock.patch.object(relaybox.Client, 'call') as call:
            self.assertFalse(mac.hello('app'))
            self.assertFalse(mac.hello('agent'))
        call.assert_not_called()

    def test_switched_off_what_is_written_down_it_is_not_said(self):
        mac = self.computer(ALEX)
        self.assertFalse(mac.hello('app'))
        self.login(mac, ALEX)
        mac._hello_thread.join(10)
        mac.cfg['usage'] = False
        self.relay.rows('delete from installs')
        os.remove(os.path.join(mac.dir, 'install.json'))
        mac.install_id()
        self.assertFalse(mac.hello('app'))
        self.assertEqual(self.installs(), [])

    def test_a_computer_in_use_before_this_is_not_a_new_one(self):
        alex = self.person(ALEX)
        self.assertFalse(os.path.exists(os.path.join(alex.dir, 'install.json')))      # logged in, and never started with this version
        self.assertFalse(alex.hello('app'))
        self.assertEqual(self.installs(), [])
        alex.client.me()
        self.assertEqual(alex._new_install(), '')                                   # and its requests say no number

    def test_a_relay_that_cannot_be_reached_is_told_at_the_next_start(self):
        mac = self.computer(ALEX)
        self.assertFalse(mac.hello('agent'))
        self.login(mac, ALEX)
        mac._hello_thread.join(10)
        self.relay.rows('delete from installs')
        mac._save('install.json', {'id': mac.install_id()})                         # as if the login's word had not arrived
        url, mac.cfg['relay'] = mac.cfg['relay'], 'http://127.0.0.1:9'
        self.assertFalse(mac.hello('agent'))
        mac.cfg['relay'] = url
        self.assertTrue(mac.hello('agent'))
        self.assertEqual(self.installs(), [('agent', '')])

    def test_a_core_run_by_hand_does_not_say_it(self):
        mac = self.computer(ALEX)
        mac.cfg['relay'] = self.url
        self.assertFalse(mac.hello('other'))
        self.assertEqual(self.installs(), [])


class Notices(Fixture):
    """The Mac app says whether macOS showed a notification; when not, it is said another way and the page reminds its
    owner how to switch them on."""

    def test_a_notification_that_did_not_show_is_not_said_another_way_and_its_owner_is_reminded(self):
        alex = self.person(ALEX)
        self.assertIsNone(alex.state()['notices_off'])
        with mock.patch.object(app_module.subprocess, 'run') as run:
            said = alex.handle('POST', 'notice-said', {}, {'shown': False, 'title': 'Mia 问了你一个问题', 'body': '草稿已写好，等你确认', 'app': 'Co Team 3 Dev'})
        self.assertEqual(said, (200, {'ok': True}))
        run.assert_not_called()                                                     # no script's notification (it opened the script editor)
        self.assertEqual(alex.state()['notices_off'], {'app': 'Co Team 3 Dev'})
        self.assertEqual([(e['name'], e['props']) for e in alex.usage.first()[0]], [('notice', {'shown': False, 'backup': False})])
        alex.handle('POST', 'notice-hush', {}, {})                                    # "do not remind me"
        self.assertIsNone(alex.state()['notices_off'])
        with mock.patch.object(app_module.time, 'time', return_value=time.time() + 60):
            alex.handle('POST', 'notice-said', {}, {'shown': False})
        self.assertEqual(alex.state()['notices_off'], {'app': 'Co Team 3'})          # it did not show again: reminded again
        after = alex.badge()['last']
        self.assertEqual(alex.handle('POST', 'notice-test', {}, {}), (200, {'ok': True}))     # "try a notification"
        self.assertEqual([e['kind'] for e in alex.badge(after)['events']], ['test'])
        alex.handle('POST', 'notice-said', {}, {'shown': True})
        self.assertIsNone(alex.state()['notices_off'])                                # one showed: switched on
        self.assertTrue({'notice-said', 'notice-test', 'notice-settings'} <= app_module.NOT_FOR_BROWSER)

    def test_the_settings_are_opened_where_they_are(self):
        alex = self.person(ALEX)
        with mock.patch.object(app_module.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run:
            self.assertEqual(alex.handle('POST', 'notice-settings', {}, {}), (200, {'ok': True}))
        self.assertEqual(run.call_args[0][0], ['/usr/bin/open', app_module.App.NOTICE_SETTINGS[0]])


class Diagnostics(Fixture):
    def test_its_owner_sees_what_is_sent_and_sends_it(self):
        alex = self.person(ALEX)
        shell = os.path.join(self.tmp.name, 'shell.log')
        with open(shell, 'w', encoding='utf-8') as f:
            f.write(''.join('%d line %d\n' % (n, n) for n in range(300)))
        with open(os.path.join(alex.dir, 'agent.log'), 'w', encoding='utf-8') as f:
            f.write('agent: updated; started again by launchd\n')
        with mock.patch.dict(os.environ, {'COTEAM3_SHELL_LOG': shell}):
            status, out = alex.handle('GET', 'diagnostics', {}, {})
        self.assertEqual(status, 200)
        text = out['text']
        self.assertIn('Co Team 3 诊断信息', text)
        self.assertIn('299 line 299', text)
        self.assertNotIn('99 line 99\n', text)                                     # the last lines only
        self.assertIn('started again by launchd', text)
        self.assertEqual(alex.handle('POST', 'diagnostics', {}, {'text': text, 'note': '一直在转圈'}), (200, {'ok': True}))
        sent = self.relay.row('select email, note, body from diagnostics')
        self.assertEqual((sent['email'], sent['note'], sent['body']), (ALEX, '一直在转圈', text))
        self.assertEqual(alex.handle('POST', 'diagnostics', {}, {'text': ' '})[0], 400)
        nobody = self.computer(MIA)
        self.assertEqual(nobody.handle('POST', 'diagnostics', {}, {'text': 'x'})[0], 409)

    def test_the_page_offers_it_outside_a_browser_only(self):
        with open(os.path.join(os.path.dirname(app_module.__file__), 'static', 'index.html'), encoding='utf-8') as f:
            page = f.read()
        self.assertIn("(S.web ? '' : '<div class=\"row\"><div class=\"t\">' + tr('发送诊断信息')", page)
        # what it shows is drawn again at once when it changes: the page redraws only when what it keeps track of changed
        self.assertIn('kept.unsaid, diag, diagBusy, picked, gcheck, gwait]);', page)      # and which of several drafts the right pane shows; the Google steps' check and wait
        # several drafts of one colleague: "‹ 2 / 5 ›" beside the title, arrows that go round
        self.assertIn('aria-label="\' + esc(tr(\'上一个\')) + \'">\' + IC.back', page)
        self.assertIn('aria-label="\' + esc(tr(\'下一个\')) + \'">\' + IC.fwd', page)
        self.assertNotIn('class="zt"', page)
        # Google's sources waiting for the team: an admin gets a line that goes to "shared connections", not grey words
        self.assertIn('<button class="addb" data-do="team" data-part="shared">', page)
        self.assertNotIn('<button class="lk" data-do="team" data-part="shared">去设置</button>', page)


if __name__ == '__main__':
    unittest.main()
