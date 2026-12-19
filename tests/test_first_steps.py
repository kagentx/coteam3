"""What a person meets first: the steps the page walks them through, the keys of the quick question window, and where
the login is kept on their computer."""
import json
import os
import sys
import threading
import time
import unittest
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flow import ALEX, MIA, Fixture  # noqa: E402
from coteam3 import keychain, server  # noqa: E402
from coteam3.app import App  # noqa: E402

ALEX_KEY, MIA_KEY = 'alex-chen-example-com', 'mia-lin-example-com'


class FirstSteps(Fixture):
    def steps(self, app):
        g = app.state()['guide']
        return g['show'], g['ask'], g['confirm'], g['third'], g['draft']

    def test_once_round_with_oneself_then_a_colleague(self):
        alex = self.person(ALEX)
        alex.tick(time.time())
        self.assertEqual(self.steps(alex), (True, False, False, False, ''))
        self.assertTrue(alex.state()['guide']['admin'])

        cid = alex.ask({'to': ALEX_KEY, 'text': '我这周主要在做什么？'})[1]['id']        # the first step: a question to oneself
        self.assertEqual(self.steps(alex)[:3], (True, True, False))
        alex.tick(time.time())                                                          # the own agent drafts
        self.assertEqual(self.steps(alex), (True, True, False, False, 'ready'))
        self.assertEqual(alex.confirm({'id': cid, 'kind': 'answered', 'text': '在做发布。'})[0], 200)
        self.assertEqual(self.steps(alex), (True, True, True, False, ''))

        self.assertEqual(alex.invite({'emails': [MIA]})[0], 200)                        # the third step, for an admin: someone is invited
        self.assertEqual(self.steps(alex)[0], False)                                    # all done: the steps are not shown any more

        # a step that was done stays done when the conversation it was done in is cleared
        self.assertEqual(alex.delete({'with': ALEX_KEY, 'all': True})[0], 200)
        self.assertEqual(self.steps(alex)[:4], (False, True, True, True))

    def test_who_was_invited_asks_a_colleague_as_the_third_step(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        g = mia.state()['guide']
        self.assertEqual((g['show'], g['admin'], g['third']), (True, False, False))
        mia.ask({'to': ALEX_KEY, 'text': '周四的发布谁值班？'})
        self.assertTrue(mia.state()['guide']['third'])
        self.assertFalse(mia.state()['guide']['ask'])                                   # that was not a question to herself

    def test_the_steps_can_be_put_away(self):
        alex = self.person(ALEX)
        self.assertEqual(alex.handle('POST', 'guide', {}, {'off': True}), (200, {'ok': True}))
        self.assertEqual(self.steps(alex)[0], False)
        again = App(alex.dir, alex.home)                                                 # the app is opened again: still put away
        self.assertFalse(again.state()['guide']['show'])

    def test_the_keys_of_the_quick_question_window(self):
        alex = self.computer(ALEX)
        self.assertEqual(alex.handle('GET', 'badge', {}, None)[1]['quick_key'], 'alt+shift+space')      # before anyone logged in, too
        self.login(alex, ALEX)
        alex.create_team({'name': 'Release crew'})
        self.assertEqual(alex.handle('POST', 'quick-key', {}, {'key': 'cmd+q'})[0], 400)                # only what is on the list
        self.assertEqual(alex.handle('POST', 'quick-key', {}, {'key': ''})[0], 200)                     # none at all
        self.assertEqual(alex.handle('GET', 'badge', {}, None)[1]['quick_key'], '')
        self.assertEqual(alex.handle('POST', 'quick-key', {}, {'key': 'alt+shift+a'})[0], 200)
        st = alex.state()
        self.assertEqual(st['quick_key'], 'alt+shift+a')
        self.assertIn({'key': '', 'label': '不用快捷键'}, st['quick_keys'])

    def test_the_quick_question_page_is_served(self):
        alex = self.computer(ALEX)
        httpd = server.serve(alex, 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        for path in ('/quick', '/quick/close', '/quick/open?peer=mia'):                 # the last two: where the page goes to be closed
            with urllib.request.urlopen('http://127.0.0.1:%d%s' % (httpd.server_address[1], path), timeout=10) as r:
                self.assertIn('window.latQuick', r.read().decode('utf-8'), path)


class WhatTheListSays(Fixture):
    """Of each colleague, the page's list says in a line what there is to do: a draft that waits (and how many places
    its agent was not sure of), or a question no draft could be written for."""
    def row(self, app, who):
        return next(c for c in app.state()['colleagues'] if c['slug'] == who)

    def test_a_draft_that_waits_and_how_sure_it_is(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        alex.ask({'to': MIA_KEY, 'text': '下周的发布还按周四上线吗？'})
        self.assertEqual(self.row(mia, ALEX_KEY)['need'], 0)                             # nothing drafted yet
        mia.tick(time.time())
        r = self.row(mia, ALEX_KEY)
        self.assertEqual((r['need'], r['unsure'], r['manual']), (1, 1, False))           # the replaced assistant is unsure of one thing
        self.assertEqual(self.row(alex, MIA_KEY)['need'], 0)                             # the one who asked has nothing to confirm

    def test_a_question_no_draft_could_be_written_for(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        alex.ask({'to': MIA_KEY, 'text': '下周的发布还按周四上线吗？'})
        with mock.patch('coteam3.models.exe', return_value=''):                 # no assistant on her computer
            mia.tick(time.time())
            r = self.row(mia, ALEX_KEY)
        self.assertEqual((r['need'], r['manual']), (1, True))                            # it waits for her, and the answer is hers to write


class Seats(Fixture):
    def test_a_free_team_is_full_at_three_and_the_page_says_so(self):
        alex = self.person(ALEX)
        self.assertEqual(alex.invite({'emails': [MIA]})[0], 200)
        r = alex.state()['roster']
        self.assertEqual((r['plan'], r['seats'], r['used']), ('free', 3, 2))             # who was invited takes a place already
        status, out = alex.invite({'emails': ['sam.wu@example.com', 'kim.lee@example.com']})        # one place, two people: nobody is invited
        self.assertEqual(status, 409)
        self.assertIn('免费版的团队最多 3 人', out['error'])
        self.assertIn('还能再邀请 1 人，这次填了 2 人', out['error'])
        self.assertEqual([i['id'] for i in alex.state()['roster']['invites']], [MIA])
        self.assertEqual(alex.invite({'emails': ['sam.wu@example.com']})[0], 200)
        status, out = alex.invite({'emails': ['kim.lee@example.com']})
        self.assertEqual(status, 409)
        self.assertIn('名额已经用完', out['error'])
        self.assertEqual(alex.state()['roster']['used'], 3)


class Kept:
    """A keychain that is a dict."""
    def __init__(self):
        self.held, self.writes, self.readable, self.writable = {}, 0, True, True

    def read(self):
        return dict(self.held) if self.readable else None

    def write(self, secrets):
        self.writes += 1
        if self.writable:
            self.held = dict(secrets)
        return self.writable


class Login(Fixture):
    def at(self, name, vault):
        base = os.path.join(self.tmp.name, name)
        os.makedirs(os.path.join(base, 'home'), exist_ok=True)
        return App(os.path.join(base, 'state'), os.path.join(base, 'home'), vault=vault)

    def in_file(self, app):
        with open(os.path.join(app.dir, 'config.json'), encoding='utf-8') as f:
            return json.load(f)

    def test_the_login_is_in_the_keychain_and_not_in_the_file(self):
        vault = Kept()
        alex = self.at('alex', vault)
        self.login(alex, ALEX)
        self.assertNotIn('token', self.in_file(alex))
        self.assertEqual(self.in_file(alex)['email'], ALEX)                             # what is no secret is in the file as before
        self.assertEqual(list(vault.held), ['token'])
        again = self.at('alex', vault)                                                  # the app is opened again
        self.assertTrue(again.logged_in())
        self.assertEqual(again.create_team({'name': 'Release crew'})[0], 200)           # and the login works at the relay
        self.assertTrue(again.state()['keychain'])
        writes = vault.writes
        again.rename({'name': 'Alex C'})                                                # saving what is no secret does not touch the keychain
        self.assertEqual(vault.writes, writes)
        again.logout({})
        self.assertEqual(vault.held, {})
        self.assertFalse(self.at('alex', vault).logged_in())

    def test_a_login_that_was_in_the_file_is_moved(self):
        before = self.at('alex', None)                                                  # before there was a keychain
        self.login(before, ALEX)
        token = self.in_file(before)['token']
        vault = Kept()
        now = self.at('alex', vault)
        self.assertEqual(vault.held, {'token': token})
        self.assertNotIn('token', self.in_file(now))
        self.assertTrue(now.logged_in())

    def test_without_a_keychain_that_works_the_login_stays_in_the_file(self):
        vault = Kept()
        vault.readable = False                                                          # it cannot be read: it is left alone
        alex = self.at('alex', vault)
        self.login(alex, ALEX)
        self.assertIn('token', self.in_file(alex))
        self.assertEqual(vault.writes, 0)
        self.assertTrue(self.at('alex', vault).logged_in())

        full = Kept()
        full.writable = False                                                           # it can be read but not written
        mia = self.at('mia', full)
        self.login(mia, ALEX)
        self.assertIn('token', self.in_file(mia))
        self.assertTrue(self.at('mia', full).logged_in())

    def test_what_is_said_to_the_keychain(self):
        said = []

        def run(args, lines=None):
            said.append((args, lines))
            return (0, 'eyJ0b2tlbiI6ICJhYmMifQ==\n') if args[0] == 'find-generic-password' else (0, '')
        v = keychain.Vault('Co Team 3 "x"', run)
        self.assertEqual(v.read(), {'token': 'abc'})
        self.assertTrue(v.write({'token': 'abc'}))
        args, lines = said[1]
        self.assertEqual(args, ['-i'])                                                   # the secret is not on the command line
        self.assertIn('-s "Co Team 3 x"', lines)
        gone = keychain.Vault('none', lambda args, lines=None: (keychain.NOT_THERE, ''))
        self.assertEqual(gone.read(), {})                                               # nothing kept yet
        self.assertIsNone(keychain.Vault('locked', lambda args, lines=None: (51, '')).read())      # cannot be used now


if __name__ == '__main__':
    unittest.main()
