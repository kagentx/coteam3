"""The relay, asked over HTTP the way the app asks it. Mail goes nowhere (DevMail): the code is read from what would
have been sent."""
import contextlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'relay'))
import server as relay_server  # noqa: E402

APP = relay_server.IDS_APP          # what an app of now says it is
IDS = {'alex.chen@example.com': 'ualex', 'mia.lin@example.com': 'umia', 'sam.wu@example.com': 'usam'}
A, M, S_ = IDS['alex.chen@example.com'], IDS['mia.lin@example.com'], IDS['sam.wu@example.com']


def seed(relay):
    """The test accounts get user ids that read well in a test (the relay makes random ones)."""
    made = relay._new_id
    relay._new_id = lambda email: IDS.get(email) or made(email)


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.mail = relay_server.DevMail(quiet=True)
        self.relay = relay_server.Relay(os.path.join(self.dir.name, 'relay.db'), self.mail, code_gap=0)
        seed(self.relay)
        self.server = relay_server.serve(self.relay, port=0)
        self.base = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.relay.db.close()
        self.dir.cleanup()

    def call(self, method, path, body=None, token=None, timeout=10):
        """-> (status, what was answered)"""
        data = json.dumps(body).encode('utf-8') if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header('Content-Type', 'application/json')
        if token:
            req.add_header('Authorization', 'Bearer ' + token)
        req.add_header('X-Coteam3-App', APP)            # the app as it is now: an older one is told to update
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode('utf-8'))

    def ok(self, method, path, body=None, token=None, **more):
        status, out = self.call(method, path, body, token, **more)
        self.assertEqual(status, 200, out)
        return out

    def operator(self, *args):
        """What whoever runs the relay types, on the folder the running relay keeps its database in. -> what it printed"""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            relay_server.main(['--data', self.dir.name] + list(args))
        return out.getvalue()

    def code(self, email):
        return re.search(r'\b(\d{6})\b', [m for m in self.mail.sent if m['to'] == email][-1]['text']).group(1)

    def login(self, email):
        self.ok('POST', '/v1/login/start', {'email': email})
        return self.ok('POST', '/v1/login/finish', {'email': email, 'code': self.code(email)})['token']

    def team(self, *others):
        """Alex makes a team and invites the others, who join. -> (team id, {first name: token})"""
        tokens = {'alex': self.login('alex.chen@example.com')}
        team = self.ok('POST', '/v1/teams', {'name': 'Release crew'}, tokens['alex'])['id']
        for email in others:
            self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [email]}, tokens['alex'])
            tokens[email.split('.')[0]] = self.login(email)
            self.ok('POST', '/v1/teams/%s/join' % team, {}, tokens[email.split('.')[0]])
        return team, tokens


class Login(Case):
    def test_a_code_lets_its_address_in_once(self):
        self.ok('POST', '/v1/login/start', {'email': 'Mia.Lin@Example.com'})
        code = self.code('mia.lin@example.com')
        out = self.ok('POST', '/v1/login/finish', {'email': 'mia.lin@example.com', 'code': code})
        self.assertEqual(self.ok('GET', '/v1/me', token=out['token'])['email'], 'mia.lin@example.com')
        self.assertEqual(self.call('POST', '/v1/login/finish', {'email': 'mia.lin@example.com', 'code': code})[0], 400)

    def test_a_wrong_code_is_refused_and_five_of_them_end_it(self):
        self.ok('POST', '/v1/login/start', {'email': 'mia.lin@example.com'})
        code = self.code('mia.lin@example.com')
        wrong = '%06d' % ((int(code) + 1) % 10 ** 6)
        for _ in range(5):
            self.assertEqual(self.call('POST', '/v1/login/finish', {'email': 'mia.lin@example.com', 'code': wrong})[1]['error'], 'wrong_code')
        self.assertEqual(self.call('POST', '/v1/login/finish', {'email': 'mia.lin@example.com', 'code': code})[1]['error'], 'expired')

    def test_no_token_no_answer(self):
        self.assertEqual(self.call('GET', '/v1/me')[0], 401)
        self.assertEqual(self.call('GET', '/v1/me', token='made-up')[0], 401)
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': 'not an address'})[1]['error'], 'bad_email')

    def test_a_relay_told_which_mail_domains_lets_in_those_only(self):
        self.relay.allow_domains = {'example.com'}
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': 'sam.wu@elsewhere.org'})[1]['error'], 'not_allowed')
        self.assertEqual(self.mail.sent, [])
        self.login('mia.lin@example.com')

    def test_a_second_code_right_away_is_not_sent(self):
        self.relay.code_gap = 30
        self.ok('POST', '/v1/login/start', {'email': 'mia.lin@example.com'})
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': 'mia.lin@example.com'})[0], 429)


class Limits(Case):
    def test_one_place_does_not_get_code_after_code(self):
        self.relay.limits['ip_codes'] = (3, 3600)
        for n in range(3):
            self.ok('POST', '/v1/login/start', {'email': 'person%d@example.com' % n})
        status, out = self.call('POST', '/v1/login/start', {'email': 'person9@example.com'})
        self.assertEqual((status, out['error']), (429, 'too_many'))
        self.assertEqual(len(self.mail.sent), 3)

    def test_behind_a_proxy_the_place_is_what_the_proxy_says(self):
        self.relay.limits['ip_codes'] = (1, 3600)
        self.relay.ip_header = 'Fly-Client-IP'
        ask = lambda email, ip: self._start(email, {'Fly-Client-IP': ip})
        self.assertEqual(ask('a@example.com', '203.0.113.5'), 200)
        self.assertEqual(ask('b@example.com', '203.0.113.5'), 429)          # the same place again
        self.assertEqual(ask('c@example.com', '203.0.113.6'), 200)          # another one
        self.relay.ip_header = ''                                           # no proxy named: a header is only what someone wrote
        self.assertEqual(ask('d@example.com', '198.51.100.1'), 200)
        self.assertEqual(ask('e@example.com', '198.51.100.2'), 429)

    def _start(self, email, headers):
        req = urllib.request.Request(self.base + '/v1/login/start', data=json.dumps({'email': email}).encode(), method='POST',
                                     headers=dict(headers, **{'Content-Type': 'application/json'}))
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            with e:
                return e.code

    def test_one_address_is_not_sent_code_after_code(self):
        self.relay.limits['email_codes'] = (2, 3600)
        for _ in range(2):
            self.ok('POST', '/v1/login/start', {'email': 'mia.lin@example.com'})
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': 'mia.lin@example.com'})[1]['error'], 'too_many')
        self.ok('POST', '/v1/login/start', {'email': 'sam.wu@example.com'})

    def test_a_mail_that_does_not_go_out_is_said_and_asking_again_need_not_wait(self):
        self.relay.code_gap = 30
        with mock.patch.object(self.mail, 'send', side_effect=OSError('no route to the mail server')):
            status, out = self.call('POST', '/v1/login/start', {'email': 'mia.lin@example.com'})
        self.assertEqual((status, out['error']), (502, 'mail_failed'))
        self.ok('POST', '/v1/login/start', {'email': 'mia.lin@example.com'})        # at once: no code had gone out
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': 'mia.lin@example.com'})[1]['error'], 'wait')

    def test_what_the_relay_may_mail_in_a_day_is_kept_to(self):
        self.relay.limits['mail_day'] = (2, 86400)
        team, t = self.team()                                               # one mail: Alex's code
        out = self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': ['mia.lin@example.com', 'sam.wu@example.com']}, t['alex'])
        self.assertEqual((out['invited'], out['unmailed']), (['mia.lin@example.com', 'sam.wu@example.com'], ['sam.wu@example.com']))
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': 'sam.wu@example.com'})[1]['error'], 'mail_busy')
        self.relay.limits['mail_day'] = (0, 86400)
        self.assertEqual(self.ok('POST', '/v1/teams/%s/join' % team, {}, self.login('sam.wu@example.com'))['me']['role'], 'member')    # invited all the same

    def test_a_team_invites_only_so_many_in_a_day(self):
        self.relay.limits['team_invites'] = (2, 86400)
        self.relay.plans['free'] = None                             # however many the team may have
        team, t = self.team()
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': ['a@example.com', 'b@example.com']}, t['alex'])
        self.assertEqual(self.call('POST', '/v1/teams/%s/invites' % team, {'emails': ['c@example.com']}, t['alex'])[1]['error'], 'invites_limit')


class Operator(Case):
    def test_a_copy_of_the_database_is_whole_and_says_nothing_without_the_key(self):
        team, t = self.team('mia.lin@example.com')
        pair = 'conv/p-ualex--umia/'
        self.ok('POST', '/v1/teams/%s/files' % team, {'put': {pair + 'meta.json': {'id': 'p', 'from': A, 'to': M},
                                                              pair + 'q-1.json': {'id': '1', 'by': A, 'text': 'XYZZY'}}}, t['alex'])
        copy = os.path.join(self.dir.name, 'copy', 'backup.db')
        os.makedirs(os.path.dirname(copy))
        relay_server.main(['--data', self.dir.name, '--backup', copy])          # while the relay runs
        with open(copy, 'rb') as f:
            self.assertNotIn(b'XYZZY', f.read())
        again = relay_server.Relay(copy, self.mail, key=self.relay.key)
        self.assertEqual([f['body']['text'] for f in again.changes(team, 'mia.lin@example.com')['files'] if f['path'].endswith('q-1.json')], ['XYZZY'])
        again.db.close()
        self.assertEqual(os.listdir(os.path.dirname(copy)), ['backup.db'])       # one file, nothing beside it


class Teams(Case):
    def test_who_makes_a_team_is_its_admin(self):
        team, t = self.team()
        view = self.ok('GET', '/v1/teams/' + team, token=t['alex'])
        self.assertEqual(view['me'], {'email': 'alex.chen@example.com', 'slug': A, 'id': A, 'role': 'admin'})
        self.assertEqual([(m['name'], m['role']) for m in view['members']], [('Alex Chen', 'admin')])

    def test_an_invited_address_joins_and_any_other_does_not(self):
        team, t = self.team('mia.lin@example.com')
        self.assertIn('invited you', [m for m in self.mail.sent if m['to'] == 'mia.lin@example.com'][0]['subject'])
        self.assertEqual(len(self.ok('GET', '/v1/teams/' + team, token=t['mia'])['members']), 2)
        sam = self.login('sam.wu@elsewhere.org')
        self.assertEqual(self.call('POST', '/v1/teams/%s/join' % team, {}, sam)[1]['error'], 'not_invited')
        self.assertEqual(self.call('GET', '/v1/teams/' + team, token=sam)[1]['error'], 'not_member')

    def test_nobody_joins_by_their_address_alone_whatever_the_rules_say(self):
        team, t = self.team()
        out = self.ok('PUT', '/v1/teams/%s/rules' % team, {'join_domains': ['example.com'], 'banned_kinds': ['gmail']}, t['alex'])
        self.assertEqual(out, {'banned_kinds': ['gmail']})                 # there is no such rule: it is not kept
        mia = self.login('mia.lin@example.com')
        self.assertEqual(self.call('POST', '/v1/teams/%s/join' % team, {}, mia)[1]['error'], 'not_invited')
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': ['mia.lin@example.com']}, t['alex'])
        self.assertEqual(self.ok('POST', '/v1/teams/%s/join' % team, {'name': 'Mia'}, mia)['me']['role'], 'member')

    def test_a_personal_address_logs_in_like_any_other(self):
        token = self.login('someone.name@gmail.com')
        team = self.ok('POST', '/v1/teams', {'name': 'Two friends'}, token)
        me = team['me']
        self.assertEqual((me['email'], me['role'], me['slug'] == me['id']), ('someone.name@gmail.com', 'admin', True))
        self.assertRegex(me['id'], r'^u[a-z2-9]{10}$')                 # a user id, made by the relay: nothing of the address in it

    def test_only_an_admin_invites_sets_rules_and_removes(self):
        team, t = self.team('mia.lin@example.com', 'sam.wu@example.com')
        for method, path, body in (('POST', '/invites', {'emails': ['x@example.com']}), ('PUT', '/rules', {'banned_kinds': []}),
                                   ('PUT', '/members/sam.wu@example.com', {'role': 'admin'}), ('DELETE', '/members/sam.wu@example.com', None)):
            self.assertEqual(self.call(method, '/v1/teams/%s%s' % (team, path), body, t['mia'])[1]['error'], 'not_admin', path)

    def test_an_admin_who_lost_the_computer_logs_in_again_and_is_still_the_admin(self):
        team, t = self.team('mia.lin@example.com')
        self.ok('PUT', '/v1/teams/%s/device' % team, {'device': 'old-mac'}, t['alex'])
        again = self.login('alex.chen@example.com')                     # another computer: nothing carried over but the address
        self.assertEqual(self.ok('GET', '/v1/me', token=again)['teams'], [{'id': team, 'name': 'Release crew', 'role': 'admin'}])
        self.ok('PUT', '/v1/teams/%s/device' % team, {'device': 'new-mac'}, again)
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': ['sam.wu@example.com']}, again)
        alex = self.ok('GET', '/v1/teams/' + team, token=t['mia'])['members'][0]
        self.assertEqual((alex['device'], alex['role']), ('new-mac', 'admin'))

    def test_the_last_admin_cannot_go_until_another_is_made(self):
        team, t = self.team('mia.lin@example.com')
        path = '/v1/teams/%s/members/alex.chen@example.com' % team
        self.assertEqual(self.call('PUT', path, {'role': 'member'}, t['alex'])[1]['error'], 'last_admin')
        self.assertEqual(self.call('DELETE', path, token=t['alex'])[1]['error'], 'last_admin')
        self.ok('PUT', '/v1/teams/%s/members/mia.lin@example.com' % team, {'role': 'admin'}, t['alex'])
        self.ok('DELETE', path, token=t['alex'])
        self.assertEqual(self.ok('GET', '/v1/teams/' + team, token=t['mia'])['me']['role'], 'admin')
        self.assertEqual(self.call('GET', '/v1/teams/' + team, token=t['alex'])[0], 403)

    def test_someone_taken_out_reads_and_writes_nothing_more(self):
        team, t = self.team('mia.lin@example.com')
        self.ok('POST', '/v1/teams/%s/files' % team, {'put': {'presence/umia.json': {'here': 1}}}, t['mia'])
        self.ok('DELETE', '/v1/teams/%s/members/mia.lin@example.com' % team, token=t['alex'])
        self.assertEqual(self.call('GET', '/v1/teams/%s/changes' % team, token=t['mia'])[0], 403)
        self.assertEqual(self.call('POST', '/v1/teams/%s/files' % team, {'put': {'presence/umia.json': {}}}, t['mia'])[0], 403)
        gone = [f for f in self.ok('GET', '/v1/teams/%s/changes' % team, token=t['alex'])['files'] if f['path'].startswith('presence/umia')]
        self.assertTrue(gone and gone[-1]['gone'])
        what = [(r['what'], r['whom']) for r in self.ok('GET', '/v1/teams/%s/log' % team, token=t['alex'])['log']]
        self.assertIn(('removed', 'mia.lin@example.com'), what)
        self.assertIn(('created', ''), what)

    def test_the_operator_of_a_relay_can_name_an_admin(self):
        team, t = self.team('mia.lin@example.com')
        with self.relay.lock:                                       # what `--set-admin TEAM EMAIL` does
            self.relay.rows("update members set role='admin' where team=? and email=?", team, 'mia.lin@example.com')
            self.relay.changed(team)
        self.assertEqual(self.ok('GET', '/v1/teams/' + team, token=t['mia'])['me']['role'], 'admin')


ALEX, MIA, SAM = 'alex.chen@example.com', 'mia.lin@example.com', 'sam.wu@example.com'


def q(n, text='', by=A):
    return {'id': str(n), 'by': by, 'at': n, 'text': text}


class Files(Case):
    PAIR = 'conv/p-ualex--umia/'

    def test_a_conversation_is_for_its_two_people_only(self):
        team, t = self.team(MIA, SAM)
        files = '/v1/teams/%s/files' % team
        self.ok('POST', files, {'put': {self.PAIR + 'meta.json': {'id': 'p', 'from': A, 'to': M}, self.PAIR + 'q-1.json': q(1, '在吗？')}}, t['alex'])
        self.ok('POST', files, {'put': {self.PAIR + 's.json': {'state': 'looking'}}}, t['mia'])
        self.assertEqual(self.call('POST', files, {'put': {self.PAIR + 'a-1.json': q(1, by=S_)}}, t['sam'])[1]['error'], 'not_yours')
        self.assertEqual(self.call('POST', files, {'remove': [self.PAIR + 'q-1.json']}, t['sam'])[0], 403)
        seen = lambda who: sorted(f['path'].split('/')[-1] for f in self.ok('GET', '/v1/teams/%s/changes' % team, token=t[who])['files'])
        self.assertEqual(seen('alex'), ['meta.json', 'q-1.json', 's.json'])
        self.assertEqual(seen('mia'), ['meta.json', 'q-1.json', 's.json'])
        self.assertEqual(seen('sam'), [])

    def test_each_writes_their_own_part_and_nobody_in_anothers_name(self):
        team, t = self.team(MIA)
        files = '/v1/teams/%s/files' % team
        put = lambda who, name, body: self.call('POST', files, {'put': {self.PAIR + name: body}}, t[who])[0]
        self.assertEqual(put('alex', 'meta.json', {'id': 'p', 'from': M, 'to': M}), 403)        # not as someone else
        self.assertEqual(put('alex', 'meta.json', {'id': 'p', 'from': A, 'to': M}), 200)
        self.assertEqual(put('mia', 'q-1.json', q(1, by=M)), 403)                 # the questions are the asker's
        self.assertEqual(put('alex', 'q-1.json', q(1, by=M)), 403)                # and say who really asked
        self.assertEqual(put('alex', 'q-1.json', q(1, '周四上线吗？')), 200)
        self.assertEqual(put('mia', 'q-1.json', q(1, '周五上线吗？')), 403)        # nor what the other one wrote, in their name
        self.assertEqual(put('alex', 'a-1.json', q(1, by=A)), 403)               # the answers are the asked one's
        self.assertEqual(put('alex', 's.json', {'state': 'drafted'}), 403)          # and so is how far their agent is
        self.assertEqual(put('mia', 'a-1.json', q(1, by=A)), 403)
        self.assertEqual(put('mia', 'a-1.json', q(1, '是', by=M)), 200)
        self.assertEqual(put('mia', 'notes.json', {}), 403)                         # nothing else is kept there
        # either of the two puts a mark where a message was: it stays by whom it was, and says who took it away
        self.assertEqual(put('mia', 'q-1.json', {'id': '1', 'by': M, 'deleted': 5, 'deleted_by': M}), 403)
        self.assertEqual(put('mia', 'q-1.json', {'id': '1', 'by': A, 'deleted': 5, 'deleted_by': A}), 403)
        self.assertEqual(put('mia', 'q-1.json', {'id': '1', 'by': A, 'deleted': 5, 'deleted_by': M}), 200)
        gone = [f for f in self.ok('GET', '/v1/teams/%s/changes' % team, token=t['alex'])['files'] if f['path'].endswith('q-1.json')][0]
        self.assertEqual((gone['author'], gone['by'], gone['body'].get('text')), (A, MIA, None))      # author: the account; by: who wrote
        self.assertEqual(self.call('POST', files, {'put': {'presence/umia.json': {'id': A, 'name': 'Alex'}}}, t['mia'])[0], 403)

    def test_what_is_kept_is_encrypted_where_it_is_kept(self):
        team, t = self.team(MIA)
        self.ok('POST', '/v1/teams/%s/files' % team, {'put': {self.PAIR + 'meta.json': {'id': 'p', 'from': A, 'to': M},
                                                              self.PAIR + 'q-1.json': q(1, 'XYZZY 压测结果出来了吗')}}, t['alex'])
        path = os.path.join(self.dir.name, 'relay.db')
        with open(path, 'rb') as f:
            raw = f.read()
        for name in os.listdir(self.dir.name):                         # and whatever SQLite keeps beside it
            with open(os.path.join(self.dir.name, name), 'rb') as f:
                raw += f.read()
        self.assertNotIn(b'XYZZY', raw)
        self.assertNotIn('压测'.encode('utf-8'), raw)
        self.assertIn(self.PAIR.encode() + b'q-1.json', raw)            # where it is, is not hidden: only what it says
        bodies = [r['body'] for r in self.relay.rows('select body from files')]
        self.assertTrue(bodies and all(b[:3] in ('g1:', 's1:') for b in bodies))
        same = relay_server.Relay(path, self.mail, key=self.relay.key)          # the relay, started again with its key
        self.assertEqual([f['body'].get('text') for f in same.changes(team, MIA)['files'] if f['path'].endswith('q-1.json')], ['XYZZY 压测结果出来了吗'])
        same.db.close()
        other = relay_server.Relay(path, self.mail, key=os.urandom(32))         # the database without the key that goes with it
        with self.assertRaises(ValueError):
            other.changes(team, MIA)
        other.db.close()

    def test_only_what_changed_since_is_given_and_a_removed_file_says_so(self):
        team, t = self.team(MIA)
        files, changes = '/v1/teams/%s/files' % team, '/v1/teams/%s/changes' % team
        first = self.ok('POST', files, {'put': {self.PAIR + 'q-1.json': q(1)}}, t['alex'])['seq']
        self.ok('POST', files, {'put': {self.PAIR + 'q-2.json': q(2)}, 'remove': [self.PAIR + 'q-1.json']}, t['alex'])
        out = self.ok('GET', changes + '?since=%d' % first, token=t['mia'])
        self.assertEqual([(f['path'][-8:], f['gone'], f['body']) for f in out['files']], [('q-2.json', False, q(2)), ('q-1.json', True, None)])
        self.assertEqual(self.ok('GET', changes + '?since=%d' % out['seq'], token=t['mia'])['files'], [])

    def test_who_is_here_is_written_by_oneself_and_what_the_team_shares_by_an_admin(self):
        team, t = self.team(MIA)
        files = '/v1/teams/%s/files' % team
        self.ok('POST', files, {'put': {'presence/umia.json': {'id': M, 'name': 'Mia'}}}, t['mia'])
        self.assertEqual(self.call('POST', files, {'put': {'presence/ualex.json': {}}}, t['mia'])[0], 403)
        self.assertEqual(self.call('POST', files, {'put': {'team.shared.json': {}}}, t['mia'])[0], 403)
        self.ok('POST', files, {'put': {'team.shared.json': {'value': {}}}}, t['alex'])
        self.assertEqual(self.call('POST', files, {'put': {'conv/../x.json': {}}}, t['alex'])[0], 403)
        self.assertEqual(self.call('POST', files, {'put': {'anything.json': {}}}, t['alex'])[0], 403)
        self.assertEqual(self.call('POST', files, {'put': {'team.shared.json': {'x': 'y' * 300000}}}, t['alex'])[0], 413)
        paths = [f['path'] for f in self.ok('GET', '/v1/teams/%s/changes' % team, token=t['mia'])['files']]
        self.assertEqual(paths, ['presence/umia.json', 'team.shared.json'])

    def test_a_waiting_computer_is_told_within_a_moment(self):
        team, t = self.team(MIA)
        seq, got = self.ok('GET', '/v1/teams/%s/changes' % team, token=t['mia'])['seq'], {}

        def wait():
            began = time.time()
            got['out'] = self.ok('GET', '/v1/teams/%s/changes?since=%d&wait=10' % (team, seq), token=t['mia'], timeout=15)
            got['took'] = time.time() - began

        waiting = threading.Thread(target=wait)
        waiting.start()
        time.sleep(0.3)
        self.ok('POST', '/v1/teams/%s/files' % team, {'put': {self.PAIR + 'q-1.json': q(1)}}, t['alex'])
        waiting.join(12)
        self.assertEqual([f['path'] for f in got['out']['files']], [self.PAIR + 'q-1.json'])
        self.assertLess(got['took'], 3)

    def test_a_change_of_the_list_wakes_a_waiting_computer_too(self):
        team, t = self.team(MIA)
        now, got = self.ok('GET', '/v1/teams/%s/changes' % team, token=t['mia']), {}
        waiting = threading.Thread(target=lambda: got.update(self.ok(
            'GET', '/v1/teams/%s/changes?since=%d&rev=%d&wait=10' % (team, now['seq'], now['rev']), token=t['mia'], timeout=15)))
        waiting.start()
        time.sleep(0.3)
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [SAM]}, t['alex'])
        waiting.join(5)
        self.assertFalse(waiting.is_alive())
        self.assertNotEqual(got['rev'], now['rev'])


class Seats(Case):
    """A team on the free plan has three seats. Who is in takes one, and so does who is invited and not in yet."""

    def invite(self, team, token, *emails):
        """-> (status, what was answered)"""
        return self.call('POST', '/v1/teams/%s/invites' % team, {'emails': list(emails)}, token)

    def room(self, team, token):
        view = self.ok('GET', '/v1/teams/' + team, token=token)
        return view['plan'], view['seats'], view['used']

    def test_a_free_team_has_room_for_three_and_not_for_a_fourth(self):
        team, t = self.team(MIA)
        self.assertEqual(self.room(team, t['mia']), ('free', 3, 2))             # every member sees it
        self.assertEqual(self.invite(team, t['alex'], SAM)[0], 200)             # the third: just fits
        status, out = self.invite(team, t['alex'], 'dan.ho@example.com')
        self.assertEqual((status, out['error']), (402, 'seats'))
        self.assertEqual({k: out[k] for k in ('plan', 'seats', 'used', 'left', 'asked')}, {'plan': 'free', 'seats': 3, 'used': 3, 'left': 0, 'asked': 1})
        self.assertTrue(out['message'].startswith('seats=3 used=3 left=0 plan=free;'))      # for an app that keeps the message only

    def test_those_who_do_not_all_fit_are_not_invited_in_part(self):
        team, t = self.team()
        sent = len(self.mail.sent)
        status, out = self.invite(team, t['alex'], 'a@example.com', 'b@example.com', 'c@example.com')
        self.assertEqual((status, out['error'], out['left'], out['asked']), (402, 'seats', 2, 3))
        self.assertEqual(self.ok('GET', '/v1/teams/' + team, token=t['alex'])['invites'], [])
        self.assertEqual(len(self.mail.sent), sent)                             # and nobody was written to
        self.assertEqual(self.invite(team, t['alex'], 'a@example.com', 'b@example.com')[1]['invited'], ['a@example.com', 'b@example.com'])

    def test_an_invitation_takes_a_seat_and_gives_it_back_when_it_is_taken_back(self):
        team, t = self.team()
        self.assertEqual(self.invite(team, t['alex'], MIA, SAM)[0], 200)        # neither has joined
        self.assertEqual(self.room(team, t['alex']), ('free', 3, 3))
        self.assertEqual(self.invite(team, t['alex'], 'dan.ho@example.com')[1]['error'], 'seats')
        self.assertEqual(self.invite(team, t['alex'], MIA)[0], 200)             # invited once more: the seat she has already
        self.assertEqual(self.invite(team, t['alex'], ALEX, MIA)[0], 200)       # nor does who is in take another
        self.ok('DELETE', '/v1/teams/%s/invites/%s' % (team, SAM), token=t['alex'])
        self.assertEqual(self.room(team, t['alex']), ('free', 3, 2))
        self.assertEqual(self.invite(team, t['alex'], 'dan.ho@example.com')[0], 200)
        mia = self.login(MIA)                                                   # joining takes no second seat
        self.ok('POST', '/v1/teams/%s/join' % team, {}, mia)
        self.assertEqual(self.room(team, mia), ('free', 3, 3))
        self.ok('DELETE', '/v1/teams/%s/members/%s' % (team, MIA), token=t['alex'])         # and who is taken out leaves theirs
        self.assertEqual(self.room(team, t['alex']), ('free', 3, 2))

    def test_a_team_put_on_the_paid_plan_invites_on(self):
        team, t = self.team(MIA, SAM)
        self.assertEqual(self.invite(team, t['alex'], 'dan.ho@example.com')[1]['error'], 'seats')
        rev = self.ok('GET', '/v1/teams/' + team, token=t['alex'])['rev']
        self.assertIn('付费版', self.operator('--set-plan', team, 'paid'))        # while the relay runs
        view = self.ok('GET', '/v1/teams/' + team, token=t['alex'])
        self.assertEqual((view['plan'], view['seats'], view['used']), ('paid', None, 3))
        self.assertNotEqual(view['rev'], rev)                                   # every member's computer reads the list again
        self.assertEqual(self.invite(team, t['alex'], 'dan.ho@example.com', 'eve.li@example.com')[0], 200)
        self.assertIn('最多 5 人', self.operator('--set-plan', team, 'paid', '--seats', '5'))         # a number for this one team
        self.assertEqual(self.room(team, t['alex']), ('paid', 5, 5))
        self.assertEqual(self.invite(team, t['alex'], 'fay.xu@example.com')[1]['left'], 0)
        self.assertEqual(self.ok('GET', '/v1/teams/%s/log' % team, token=t['alex'])['log'][0]['detail'], 'paid seats=5')

    def test_a_team_given_fewer_seats_keeps_its_people_and_invites_nobody(self):
        team, t = self.team(MIA, SAM)
        self.operator('--set-plan', team, 'paid')
        self.assertEqual(self.invite(team, t['alex'], 'dan.ho@example.com', 'eve.li@example.com')[0], 200)
        dan = self.login('dan.ho@example.com')
        self.ok('POST', '/v1/teams/%s/join' % team, {}, dan)
        self.operator('--set-plan', team, 'free')
        self.assertEqual(self.room(team, dan), ('free', 3, 5))                  # four are in, one is invited: nobody is put out
        self.assertEqual(len(self.ok('GET', '/v1/teams/' + team, token=t['alex'])['members']), 4)
        self.assertEqual(self.invite(team, t['alex'], 'fay.xu@example.com')[1]['error'], 'seats')
        eve = self.login('eve.li@example.com')                                  # and the one invited before does not get in
        self.assertEqual(self.call('POST', '/v1/teams/%s/join' % team, {}, eve)[1]['error'], 'seats')

    def test_how_many_seats_the_free_plan_has_is_said_when_the_relay_is_started(self):
        five = relay_server.Relay(os.path.join(self.dir.name, 'five.db'), self.mail, free_seats=5)
        any_number = relay_server.Relay(':memory:', self.mail, free_seats=0)
        self.assertEqual((five.plans['free'], any_number.plans['free']), (5, None))
        five.db.close()
        any_number.db.close()
        with self.assertRaises(SystemExit):
            self.operator('--set-plan', 'ffffffffffff', 'paid')                 # no such team
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.operator('--set-plan', 'ffffffffffff', 'gold')                 # no such plan

    def test_a_database_from_before_there_were_plans_is_free(self):
        path = os.path.join(self.dir.name, 'old.db')
        old = sqlite3.connect(path)
        old.execute('create table teams(id text primary key, name text, made real, by text, rules text, seq integer, rev integer, key text)')
        old.execute("insert into teams values('aaaaaaaaaaaa', 'Old crew', 1, ?, '{}', 0, 0, '')", (ALEX,))
        old.commit()
        old.close()
        relay = relay_server.Relay(path, self.mail)
        relay._add('aaaaaaaaaaaa', ALEX, 'admin', '')
        self.assertEqual(relay.room('aaaaaaaaaaaa'), ('free', 3, 1))
        self.assertEqual(relay.view('aaaaaaaaaaaa', ALEX)['plan'], 'free')
        relay.db.close()


class Usage(Case):
    """How much the relay is used: counted as it happens, by what is seen without opening anything."""
    PAIR = 'conv/p-ualex--umia/'

    def test_a_question_is_counted_once_and_stays_counted_when_it_is_deleted(self):
        team, t = self.team(MIA)
        files = '/v1/teams/%s/files' % team
        self.ok('POST', files, {'put': {self.PAIR + 'meta.json': {'id': 'p', 'from': A, 'to': M}, self.PAIR + 'q-1.json': q(1, '周四上线吗？')}}, t['alex'])
        self.ok('POST', files, {'put': {self.PAIR + 's.json': {'state': 'drafted'}, self.PAIR + 'a-1.json': q(1, '是', by=M)}}, t['mia'])
        count = lambda: (self.relay.stats()['questions'], self.relay.stats()['answers'])
        self.assertEqual(count(), ({'all': 1, 'd7': 1}, {'all': 1, 'd7': 1}))
        self.ok('POST', files, {'put': {self.PAIR + 'q-1.json': q(1, '周四几点上线？')}}, t['alex'])        # written again: the same question
        self.ok('POST', files, {'put': {self.PAIR + 'q-1.json': {'id': '1', 'by': A, 'deleted': 5, 'deleted_by': M}}}, t['mia'])
        self.ok('POST', files, {'remove': [self.PAIR + 'q-1.json', self.PAIR + 'a-1.json', self.PAIR + 'meta.json', self.PAIR + 's.json']}, t['alex'])
        self.assertEqual(self.ok('GET', '/v1/teams/%s/changes' % team, token=t['mia'])['files'][-1]['gone'], True)
        self.assertEqual(count(), ({'all': 1, 'd7': 1}, {'all': 1, 'd7': 1}))                              # the conversation is gone, the count is not
        self.ok('POST', files, {'put': {self.PAIR + 'meta.json': {'id': 'p', 'from': A, 'to': M}, self.PAIR + 'q-1.json': q(1)}}, t['alex'])
        self.assertEqual(count()[0]['all'], 1)                                  # the same name once more: not another question
        self.ok('POST', files, {'put': {self.PAIR + 'q-2.json': q(2), self.PAIR + 'q-3.json': q(3)}}, t['alex'])
        self.assertEqual(count()[0]['all'], 3)
        s = self.relay.stats(days=3)
        self.assertEqual([(d['questions'], d['answers']) for d in s['daily']], [(3, 1), (0, 0), (0, 0)])
        self.assertEqual(s['teams']['used_7d'], 1)
        with open(os.path.join(self.dir.name, 'relay.db'), 'rb') as f:          # and what was asked is in no count
            self.assertNotIn('周四'.encode('utf-8'), f.read())

    def test_an_account_is_counted_once_a_day_and_written_down_once(self):
        team, t = self.team(MIA)
        with mock.patch.object(self.relay, 'rows', wraps=self.relay.rows) as rows:
            for _ in range(5):
                self.ok('GET', '/v1/teams/' + team, token=t['alex'])
                self.ok('GET', '/v1/teams/%s/changes' % team, token=t['mia'])
            self.assertEqual([c for c in rows.call_args_list if 'into active' in c.args[0]], [])      # both were here before: nothing is written
        self.assertEqual(self.call('GET', '/v1/me', token='made-up')[0], 401)                           # who is not logged in is nobody
        self.assertEqual(self.relay.rows('select count(*) n from active')[0]['n'], 2)
        self.relay.rows('insert into active values(?,?)', self.relay.day(1), ALEX)                      # Alex was here yesterday too
        self.relay.rows('insert into active values(?,?)', self.relay.day(10), SAM)                      # and someone ten days ago
        s = self.relay.stats(days=2)
        self.assertEqual(s['active'], {'today': 2, 'd7': 2, 'd30': 3})
        self.assertEqual([d['active'] for d in s['daily']], [2, 1])
        self.relay._seen = ('', set())                                          # the relay was started again: it has forgotten whom it saw
        self.ok('GET', '/v1/me', token=t['alex'])
        self.assertEqual(self.relay.stats()['active']['today'], 2)

    def test_whoever_runs_the_relay_reads_the_numbers_while_it_runs(self):
        team, t = self.team(MIA)
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [SAM]}, t['alex'])
        self.login('dan.ho@example.com')                                        # logged in, in no team
        self.ok('POST', '/v1/teams/%s/files' % team, {'put': {self.PAIR + 'meta.json': {'id': 'p', 'from': A, 'to': M},
                                                              self.PAIR + 'q-1.json': q(1, 'XYZZY')}}, t['alex'])
        s = json.loads(self.operator('--stats', '--json', '--days', '2'))
        self.assertEqual(s['teams'], {'free': 1, 'paid': 0, 'all': 1, 'used_7d': 1})
        self.assertEqual(s['accounts'], {'in_teams': 2, 'invited': 1, 'no_team': 1})
        self.assertEqual((s['questions']['all'], s['answers']['all'], len(s['daily'])), (1, 0, 2))
        said = self.operator('--stats')
        for line in ('团队：1 个（免费 1，付费 0）', '账号：2 个在团队里；1 个收到邀请还没加入；1 个登录了但不在任何团队', '问题：累计 1 个，最近 7 天 1 个'):
            self.assertIn(line, said)
        self.assertNotIn('XYZZY', said)
        self.operator('--set-plan', team, 'paid')
        listed = json.loads(self.operator('--teams', '--json'))
        self.assertEqual([(x['id'], x['name'], x['plan'], x['seats'], x['used'], x['members'], x['admins']) for x in listed],
                         [(team, 'Release crew', 'paid', None, 3, 2, [ALEX])])
        self.assertIn('%s  付费' % team, self.operator('--teams'))
        self.assertEqual(json.loads(self.operator('--stats', '--json'))['teams']['paid'], 1)
        self.assertEqual(sorted(os.listdir(self.dir.name)), ['relay.db'])       # it needs no key, and leaves none behind
        empty = os.path.join(self.dir.name, 'elsewhere')
        with self.assertRaises(SystemExit):                                     # the wrong folder: said, not answered with zeros
            relay_server.main(['--data', empty, '--stats'])
        self.assertFalse(os.path.exists(empty))


if __name__ == '__main__':
    unittest.main()


class Ids(Case):
    """A person is a user id that never changes, whatever they log in with; files are named by it, never by an address."""

    def test_logging_in_says_the_user_id_and_it_stays(self):
        self.ok('POST', '/v1/login/start', {'email': 'someone@gmail.com'})
        first = self.ok('POST', '/v1/login/finish', {'email': 'someone@gmail.com', 'code': self.code('someone@gmail.com')})
        self.assertRegex(first['id'], r'^u[a-z2-9]{10}$')
        self.assertEqual(self.ok('GET', '/v1/me', token=first['token'])['id'], first['id'])
        self.assertEqual(self.login('someone@gmail.com') and self.relay.account_id('someone@gmail.com'), first['id'])
        self.assertEqual(dict(self.relay.row('select method, value, user from logins where user=?', first['id'])),
                         {'method': 'email', 'value': 'someone@gmail.com', 'user': first['id']})

    def test_two_addresses_that_were_one_name_are_two_people(self):
        team, t = self.team('a.b@example.com', 'a-b@example.com')         # both were a-b-example-com
        self.assertEqual(len({m['id'] for m in self.ok('GET', '/v1/teams/' + team, token=t['alex'])['members']}), 3)

    def test_a_member_is_named_by_user_id_or_address(self):
        team, t = self.team(MIA)
        self.ok('PUT', '/v1/teams/%s/members/%s' % (team, M), {'role': 'admin'}, t['alex'])
        self.assertEqual(self.ok('GET', '/v1/teams/' + team, token=t['mia'])['me']['role'], 'admin')
        self.ok('DELETE', '/v1/teams/%s/members/%s' % (team, MIA), token=t['alex'])
        self.assertEqual(self.call('GET', '/v1/teams/' + team, token=t['mia'])[0], 403)

    def test_what_was_kept_by_address_is_renamed_once(self):
        """A relay of 0.1.1: members named by a slug of their address, files too, and the address inside them."""
        team, t = self.team(MIA)
        old_a, old_m = 'alex-chen-example-com', 'mia-lin-example-com'
        key = self.relay.team_key(team)
        lock = lambda path, value: self.relay.vault.lock(key, json.dumps(value).encode(), ('%s|%s' % (team, path)).encode())
        pair = 'conv/p-%s--%s/' % (old_a, old_m)
        kept = {pair + 'meta.json': {'id': 'p-%s--%s' % (old_a, old_m), 'from': ALEX, 'to': MIA},
                pair + 'q-1.json': {'id': '1', 'by': ALEX, 'text': '周四上线吗？'},
                pair + 'a-1.json': {'id': '1', 'by': MIA, 'text': 'ok', 'covers': ['1'], 'deleted_by': ALEX},
                'presence/%s.json' % old_m: {'id': MIA, 'slug': old_m, 'name': 'Mia'},
                'team.shared.json': {'by': old_a, 'value': {'notion_token': 'secret_x'}}}
        with self.relay.lock:
            self.relay.rows("update members set slug=? where email=?", old_a, ALEX)
            self.relay.rows("update members set slug=? where email=?", old_m, MIA)
            for path, value in kept.items():
                self.relay.rows('insert into files values(?,?,?,?,?,0,?)', team, path, lock(path, value), ALEX, 1, ALEX)
            self.relay.rows("update meta set v='' where k='ids'")
        rev = self.relay.row('select rev from teams where id=?', team)['rev']
        again = relay_server.Relay(os.path.join(self.dir.name, 'relay.db'), self.mail, key=self.relay.key)
        files = {f['path']: f for f in again.changes(team, MIA)['files']}
        new = 'conv/p-%s--%s/' % (A, M)
        self.assertEqual(sorted(files), sorted([new + 'meta.json', new + 'q-1.json', new + 'a-1.json', 'presence/%s.json' % M, 'team.shared.json']))
        self.assertEqual(files[new + 'meta.json']['body'], {'id': 'p-%s--%s' % (A, M), 'from': A, 'to': M})      # its name inside too
        self.assertEqual(files[new + 'a-1.json']['body'], {'id': '1', 'by': M, 'text': 'ok', 'covers': ['1'], 'deleted_by': A})
        self.assertEqual(files['presence/%s.json' % M]['body'], {'id': M, 'slug': M, 'name': 'Mia'})
        self.assertEqual(files['team.shared.json']['body'], {'by': A, 'value': {'notion_token': 'secret_x'}})
        self.assertEqual({f['author'] for f in files.values()}, {A})
        self.assertEqual({m['email']: m['slug'] for m in again.rows('select email, slug from members where team=?', team)}, {ALEX: A, MIA: M})
        self.assertGreater(again.row('select rev from teams where id=?', team)['rev'], rev)         # every computer takes the list again
        self.assertEqual(again.rows("select path from files where path like '%example-com%'"), [])     # no address in any name
        third = relay_server.Relay(os.path.join(self.dir.name, 'relay.db'), self.mail, key=self.relay.key)      # once: not again
        self.assertEqual(sorted(f['path'] for f in third.changes(team, MIA)['files']), sorted(files))
        again.db.close()
        third.db.close()

    def test_a_team_that_cannot_be_opened_is_left_whole_and_tried_again(self):
        """Started without the package its keys were locked with (or with another key): that team is not touched at
        all, and nothing says the move is done; started again as it should be, it moves over."""
        team, t = self.team(MIA)
        old_a, old_m = 'alex-chen-example-com', 'mia-lin-example-com'
        key = self.relay.team_key(team)
        pair = 'conv/p-%s--%s/' % (old_a, old_m)
        body = self.relay.vault.lock(key, json.dumps({'id': '1', 'by': ALEX}).encode(), ('%s|%s' % (team, pair + 'q-1.json')).encode())
        with self.relay.lock:
            self.relay.rows("update members set slug=? where email=?", old_a, ALEX)
            self.relay.rows("update members set slug=? where email=?", old_m, MIA)
            self.relay.rows('insert into files values(?,?,?,?,?,0,?)', team, pair + 'q-1.json', body, ALEX, 1, ALEX)
            self.relay.rows("update meta set v='' where k='ids'")
        path = os.path.join(self.dir.name, 'relay.db')
        blind = relay_server.Relay(path, self.mail, key=os.urandom(32))          # cannot open this team
        self.assertEqual(sorted(m['slug'] for m in blind.rows('select slug from members')), [old_a, old_m])
        self.assertEqual([r['path'] for r in blind.rows('select path from files')], [pair + 'q-1.json'])
        self.assertEqual(blind.row("select v from meta where k='ids'")['v'], '')
        blind.db.close()
        again = relay_server.Relay(path, self.mail, key=self.relay.key)
        self.assertEqual([r['path'] for r in again.rows('select path from files')], ['conv/p-%s--%s/q-1.json' % (A, M)])
        self.assertEqual(again.row("select v from meta where k='ids'")['v'], '1')
        again.db.close()


class Ends(Case):
    """Which way each person used Co Team 3 on a day (the Mac app's window, a browser, a computer that runs it), and
    what is written down of how it is used: never a text, never an address."""

    def asks(self, path, token, window=''):
        req = urllib.request.Request(self.base + path, method='GET')
        req.add_header('Authorization', 'Bearer ' + token)
        req.add_header('X-Coteam3-App', APP)
        if window:
            req.add_header('X-Coteam3-Window', window)
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status

    def ends(self, day=None):
        return sorted((r['email'], r['kind']) for r in self.relay.rows('select email, kind from active_ends where day=?', day or self.relay.day()))

    def test_a_computer_says_when_its_window_was_looked_at(self):
        team, t = self.team(MIA)
        self.asks('/v1/teams/' + team, t['alex'], 'mac')
        self.asks('/v1/teams/' + team, t['mia'])
        self.asks('/v1/teams/' + team, t['mia'], 'something else')          # what it does not know is no way of using it
        self.assertEqual(self.ends(), [(ALEX, 'agent'), (ALEX, 'mac'), (MIA, 'agent')])
        with mock.patch.object(self.relay, 'rows', wraps=self.relay.rows) as rows:      # each is written down once a day
            for _ in range(3):
                self.asks('/v1/teams/' + team, t['alex'], 'mac')
                self.asks('/v1/teams/' + team, t['mia'])
            self.assertEqual([c for c in rows.call_args_list if 'active_ends' in c.args[0]], [])
        self.asks('/v1/teams/' + team, t['mia'], 'mac')                     # Mia opened her window now: that is new
        self.assertIn((MIA, 'mac'), self.ends())
        self.relay.saw(MIA, 'web')                                          # and a page in a browser (web.py)
        self.relay.saw(SAM, 'web')                                          # someone this run has not seen yet
        self.assertEqual(self.ends(), [(ALEX, 'agent'), (ALEX, 'mac'), (MIA, 'agent'), (MIA, 'mac'), (MIA, 'web'), (SAM, 'web')])
        day = self.relay._daily(self.relay.day())
        self.assertEqual((day['active'], day['ends']), (2, {'agent': 2, 'mac': 2, 'web': 2}))

    def test_an_event_is_kept_only_as_it_is_described_and_by_user_id(self):
        team, t = self.team(MIA)
        self.assertTrue(self.relay.event(MIA, team, 'web', '0.0.1', 'web_open', {'mac': 'off'}))
        self.assertTrue(self.relay.event(MIA, team, 'web', '0.0.1', 'web_mac_fail', {'what': 'revise', 'why': 'timeout'}))
        refused = [('web_open', {'mac': 'off', 'q': '周四上线吗'}),          # a field more
                   ('web_open', {'mac': '周四上线吗'}),                     # a value that is not one of its own
                   ('web_open', {}),                                        # a field less
                   ('web_open', {'mac': 1}),
                   ('asked', {'text': 'x'}),                                # no such event
                   ('web_open', 'mac=off')]
        for name, props in refused:
            self.assertFalse(self.relay.event(MIA, team, 'web', '0.0.1', name, props), (name, props))
        self.assertFalse(self.relay.event(MIA, team, 'phone', '0.0.1', 'web_open', {'mac': 'on'}))      # no such way
        kept = [dict(r) for r in self.relay.rows('select user, team, client, name, props from events order by n')]
        self.assertEqual(kept, [{'user': M, 'team': team, 'client': 'web', 'name': 'web_open', 'props': '{"mac": "off"}'},
                                {'user': M, 'team': team, 'client': 'web', 'name': 'web_mac_fail', 'props': '{"what": "revise", "why": "timeout"}'}])
        self.assertEqual(self.relay.admin_status()['events_dropped'], len(refused) + 1)
        with open(os.path.join(self.dir.name, 'relay.db'), 'rb') as f:
            kept = f.read()
        self.assertNotIn('周四'.encode('utf-8'), kept)
        self.assertEqual(self.relay.row('select count(*) n from events where user like ?', '%@%')['n'], 0)
        web = self.relay._web_week()
        self.assertEqual(web, {'opens': 1, 'mac': {'none': 0, 'off': 1, 'on': 0}, 'fails': 1, 'why': {'off': 0, 'timeout': 1}})

    def test_events_are_let_go_after_ninety_days(self):
        team, t = self.team()
        self.relay.rows("insert into events(at, day, user, team, client, version, name, props) values(0, ?, 'ualex', ?, 'web', '', 'web_open', '{\"mac\": \"on\"}')",
                        self.relay.day(relay_server.EVENT_DAYS + 1), team)
        self.relay.rows("insert into events(at, day, user, team, client, version, name, props) values(0, ?, 'ualex', ?, 'web', '', 'web_open', '{\"mac\": \"on\"}')",
                        self.relay.day(relay_server.EVENT_DAYS - 1), team)
        self.relay.event(ALEX, team, 'web', '0.0.1', 'web_open', {'mac': 'none'})
        self.assertEqual([r['day'] for r in self.relay.rows('select day from events order by day')],
                         [self.relay.day(relay_server.EVENT_DAYS - 1), self.relay.day()])


class Batches(Case):
    """What a computer wrote down reaches the relay in batches; its owner may switch all of it off, for all their
    computers and browsers at once."""

    def send(self, team, token, events, version='0.0.1'):
        return self.call('POST', '/v1/teams/%s/events' % team, {'version': version, 'events': events}, token)

    def test_a_batch_is_kept_as_far_as_it_is_described(self):
        team, t = self.team(MIA)
        at = time.time() - 3600
        status, out = self.send(team, t['mia'], [
            {'at': at, 'name': 'draft_done', 'props': {'tool': 'claude', 'result': 'ok', 'seconds': 42, 'again': False}},
            {'at': at, 'name': 'answer_sent', 'props': {'how': 'edited', 'total_s': 600, 'wait_s': 60, 'to_self': False, 'via': 'mac'}},
            {'name': 'draft_done', 'props': {'tool': 'claude', 'result': 'ok', 'seconds': -1, 'again': False}},       # no such time
            {'name': 'draft_done', 'props': {'tool': 'claude', 'result': 'ok', 'seconds': True, 'again': False}},     # a yes is no number
            {'name': 'draft_done', 'props': {'tool': 'claude', 'result': 'ok', 'seconds': '42', 'again': False}},
            {'name': 'set_confirm', 'props': {'on': 'false'}},
            {'name': 'ask', 'props': {'to': 'colleague', 'more': False, 'quote': False, 'via': 'mac', 'text': '周四上线吗'}},
            'draft_done'])
        self.assertEqual((status, out), (200, {'kept': 2, 'usage': True, 'lang': ''}))
        rows = self.relay.rows('select user, client, version, at, name from events order by n')
        self.assertEqual([(r['user'], r['client'], r['version'], r['name']) for r in rows], [(M, 'agent', '0.0.1', 'draft_done'), (M, 'agent', '0.0.1', 'answer_sent')])
        self.assertAlmostEqual(rows[0]['at'], at, places=2)                         # when it happened, not when it arrived
        self.assertEqual(self.relay.admin_status()['events_dropped'], 5)
        self.assertEqual(self.send(team, t['mia'], [{}] * (relay_server.EVENTS_AT_ONCE + 1))[0], 400)
        other, _ = self.team()                                                      # Alex's other team: Mia is not in it
        self.assertEqual(self.send(other, t['mia'], [])[0], 403)

    def test_switched_off_nothing_more_is_kept_or_counted_for_them(self):
        team, t = self.team(MIA)
        self.assertTrue(self.ok('GET', '/v1/me', token=t['mia'])['usage'])
        self.assertEqual(self.ok('PUT', '/v1/me/usage', {'on': False}, t['mia']), {'usage': False})
        self.assertEqual(self.call('PUT', '/v1/me/usage', {'on': 'no'}, t['mia'])[0], 400)
        self.assertFalse(self.ok('GET', '/v1/me', token=t['mia'])['usage'])
        out = self.ok('POST', '/v1/teams/%s/events' % team, {'events': [{'name': 'set_confirm', 'props': {'on': False}}]}, t['mia'])
        self.assertEqual(out, {'kept': 0, 'usage': False, 'lang': ''})
        self.assertFalse(self.relay.event(MIA, team, 'web', '', 'web_open', {'mac': 'on'}))
        self.assertEqual(self.relay.row('select count(*) n from events')['n'], 0)
        self.assertEqual(self.relay.admin_status()['events_dropped'], 0)            # nothing was wrong with them
        self.relay._seen = ('', {})
        Ends.asks(self, '/v1/teams/' + team, t['mia'], 'mac')
        self.relay.saw(MIA, 'web')
        self.assertEqual([k for e, k in Ends.ends(self) if e == MIA], ['agent'])     # her computer was on: counted as before
        self.assertEqual(self.relay._work_week()['off'], 1)
        self.ok('PUT', '/v1/me/usage', {'on': True}, t['mia'])                      # and on again
        self.assertTrue(self.relay.event(MIA, team, 'web', '', 'web_open', {'mac': 'on'}))

    def test_the_week_is_summed_up_for_the_admin_page(self):
        team, t = self.team(MIA)
        add = lambda name, **p: self.assertTrue(self.relay.event(MIA, team, 'agent', '', name, p))
        add('ask', to='colleague', more=False, quote=False, via='mac')
        add('ask', to='self', more=True, quote=True, via='web')
        for s in (30, 60, 90):
            add('draft_done', tool='claude', result='ok', seconds=s, again=False)
        add('draft_done', tool='codex', result='failed', seconds=5, again=True)
        add('answer_sent', how='as_is', total_s=100, wait_s=10, to_self=False, via='mac')
        add('answer_sent', how='edited', total_s=300, wait_s=30, to_self=False, via='web')
        add('answer_sent', how='own', total_s=900, wait_s=0, to_self=False, via='mac')
        add('answer_sent', how='as_is', total_s=5, wait_s=1, to_self=True, via='mac')          # asking oneself: not in the times
        add('redo', kind='rewrite', via='mac')
        add('set_confirm', on=False)
        add('set_read', kind='notion', on=False)
        w = self.relay._work_week()
        self.assertEqual(w['asks'], {'n': 2, 'to': {'self': 1, 'colleague': 1}, 'more': 1, 'web': 1})
        self.assertEqual(w['drafts']['tools'], [{'tool': 'claude', 'n': 3, 'ok': 3, 'half_s': 60}, {'tool': 'codex', 'n': 1, 'ok': 0, 'half_s': None}])
        self.assertEqual((w['drafts']['result']['ok'], w['drafts']['result']['failed'], w['drafts']['again']), (3, 1, 1))
        a = w['answers']
        self.assertEqual((a['n'], a['how']['as_is'], a['how']['edited'], a['how']['own'], a['to_self'], a['web']), (4, 2, 1, 1, 1, 1))
        self.assertEqual((a['total_half'], a['total_3q'], a['wait_half'], a['wait_3q']), (300, 900, 30, 30))
        self.assertEqual((w['redo'], w['settings']['confirm_off'], w['settings']['read_off']), ({'rewrite': 1, 'again': 0}, 1, 1))


class FirstStarts(Case):
    """A computer that runs Co Team 3 for the first time says so before anyone logs in; logged in, it says its number
    and the relay notes whose it is. And what a person sends when something is wrong."""

    def asks_as(self, token, install):
        req = urllib.request.Request(self.base + '/v1/me', method='GET')
        req.add_header('Authorization', 'Bearer ' + token)
        req.add_header('X-Coteam3-App', APP)
        req.add_header('X-Coteam3-Install', install)
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status

    def test_a_first_start_is_kept_without_anyone_and_then_found_to_be_someones(self):
        one, two = 'i' + '1' * 16, 'i' + '2' * 16
        self.assertEqual(self.ok('POST', '/v1/hello', {'install': one, 'version': '0.0.1', 'by': 'app'}), {'ok': True})
        self.ok('POST', '/v1/hello', {'install': one, 'version': '0.0.2', 'by': 'app'})              # said twice: once
        self.ok('POST', '/v1/hello', {'install': two, 'version': '0.0.1', 'by': 'agent'})
        for bad in ({'install': 'alex.chen@example.com', 'by': 'app'}, {'install': one, 'by': 'phone'}, {'install': 'i123', 'by': 'app'}):
            self.assertEqual(self.call('POST', '/v1/hello', bad)[0], 400, bad)
        rows = [dict(r) for r in self.relay.rows('select id, version, by, user from installs order by id')]
        self.assertEqual(rows, [{'id': one, 'version': '0.0.1', 'by': 'app', 'user': ''}, {'id': two, 'version': '0.0.1', 'by': 'agent', 'user': ''}])
        team, t = self.team(MIA)
        self.asks_as(t['alex'], one)
        self.asks_as(t['alex'], one)
        self.ok('PUT', '/v1/me/usage', {'on': False}, t['mia'])
        self.asks_as(t['mia'], two)                                                 # she switched it off: not hers
        self.asks_as(t['mia'], 'i' + '3' * 16)                                       # never said: nothing to note
        self.assertEqual([(r['id'], r['user']) for r in self.relay.rows('select id, user from installs order by id')], [(one, ALEX), (two, '')])
        reach = self.relay._reach(7)
        self.assertEqual((reach['opened'], reach['logged_in'], reach['in_team'], reach['by']), (2, 1, 1, {'app': 1, 'agent': 1, 'other': 0}))

    def test_first_starts_from_one_address_are_limited(self):
        self.relay.ip_header = 'X-Test-Ip'
        with mock.patch.object(relay_server, 'HELLO_LIMIT', (2, 3600)):
            said = [self.relay.hello('i%016x' % n, '0.0.1', 'app', '10.0.0.1') for n in range(2)]
            with self.assertRaises(relay_server.Refuse):
                self.relay.hello('i%016x' % 9, '0.0.1', 'app', '10.0.0.1')
            self.relay.hello('i%016x' % 8, '0.0.1', 'app', '10.0.0.2')           # another address
        self.assertEqual(said, [{'ok': True}] * 2)
        with open(os.path.join(self.dir.name, 'relay.db'), 'rb') as f:
            self.assertNotIn(b'10.0.0.1', f.read())

    def test_what_someone_sends_when_something_is_wrong(self):
        team, t = self.team(MIA)
        self.ok('POST', '/v1/diagnostics', {'body': 'Co Team 3 诊断信息\n1797 the core did not start', 'note': '打不开', 'version': '0.0.1'}, t['mia'])
        self.assertEqual(self.call('POST', '/v1/diagnostics', {'body': ''}, t['mia'])[0], 400)
        self.assertEqual(self.call('POST', '/v1/diagnostics', {'body': 'x' * (relay_server.DIAG_MAX + 1)}, t['mia'])[0], 400)
        self.assertEqual(self.call('POST', '/v1/diagnostics', {'body': 'x'})[0], 401)           # nobody: nothing
        for _ in range(relay_server.DIAG_LIMIT[0] - 1):
            self.ok('POST', '/v1/diagnostics', {'body': 'again'}, t['mia'])
        self.assertEqual(self.call('POST', '/v1/diagnostics', {'body': 'again'}, t['mia'])[0], 429)
        listed = self.relay.admin_diagnostics()['list']
        self.assertEqual((len(listed), listed[-1]['email'], listed[-1]['note'], 'body' in listed[-1]), (5, MIA, '打不开', False))
        self.assertIn('did not start', self.relay.admin_diagnostic(listed[-1]['n'])['body'])
        with self.assertRaises(relay_server.Refuse):
            self.relay.admin_diagnostic(9999)


class Later(Case):
    """What was added to the events later (12-18): fields an older core does not send, notifications, and first starts
    of a core run by hand that are not counted."""

    def test_a_draft_may_say_how_unsure_it_was_and_what_became_of_it_or_not(self):
        team, t = self.team(MIA)
        base = {'tool': 'claude', 'result': 'ok', 'seconds': 30, 'again': False}
        keep = lambda p: self.relay.event(MIA, team, 'agent', '', 'draft_done', p)
        self.assertTrue(keep(base))                                                  # an older core
        self.assertTrue(keep(dict(base, unsure=3, held='unsure')))
        self.assertTrue(keep(dict(base, unsure=0, held='sent')))
        self.assertTrue(keep(dict(base, unsure=2, held='confirm')))
        self.assertFalse(keep(dict(base, unsure=-1, held='sent')))
        self.assertFalse(keep(dict(base, unsure=1, held='maybe')))
        self.assertFalse(keep(dict(base, unsure=1, held='sent', why='因为…')))
        self.assertTrue(self.relay.event(MIA, team, 'agent', '', 'notice', {'shown': False, 'backup': True}))
        self.assertTrue(self.relay.event(MIA, team, 'agent', '', 'notice', {'shown': True, 'backup': False}))
        w = self.relay._work_week()
        d = w['drafts']
        self.assertEqual((d['n'], d['told'], d['unsure_any'], d['unsure_items']), (4, 3, 2, 5))
        self.assertEqual((d['held']['sent'], d['held']['unsure'], d['held']['confirm']), (1, 1, 1))
        self.assertEqual(w['notices'], {'n': 2, 'shown': 1, 'backup': 1})

    def test_a_core_run_by_hand_is_not_a_computer_started_for_the_first_time(self):
        self.assertEqual(self.ok('POST', '/v1/hello', {'install': 'i' + '7' * 16, 'version': '0.0.1', 'by': 'other'}), {'ok': True})
        self.assertEqual(self.relay.row('select count(*) n from installs')['n'], 0)
