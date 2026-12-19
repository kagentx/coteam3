"""What the relay needs to be run for people its author does not know: invitation codes, a login that ends, a limit on
what a team keeps, a team that can be deleted, an app that is told when it is too old, and the page at /admin."""
import calendar
import json
import os
import sqlite3
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_relay import A, M, Case, relay_server  # noqa: E402

ALEX, MIA, SAM, BOSS = 'alex.chen@example.com', 'mia.lin@example.com', 'sam.wu@example.com', 'boss@example.com'
PAIR = 'conv/p-%s--%s/' % (A, M)


def q(n, text='在吗？', by=A):
    return {'id': str(n), 'by': by, 'text': text, 'at': n}



class Lengths(Case):
    """A request that says a length that is no length is turned away at once, not read until its sender stops."""

    def test_a_negative_or_unreadable_length_is_refused(self):
        import http.client
        port = int(self.base.rsplit(':', 1)[1])
        for said in ('-1', 'abc'):
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            c.putrequest('POST', '/v1/login/start')
            c.putheader('Content-Type', 'application/json')
            c.putheader('Content-Length', said)
            c.endheaders()              # and nothing after it: read(-1) would wait here until the timeout
            r = c.getresponse()
            self.assertEqual((said, r.status, json.loads(r.read())['error']), (said, 400, 'bad_json'))
            c.close()


class Codes(Case):
    """Where codes are asked for, a team is started with one, once. Who is invited into a team needs none."""

    def setUp(self):
        super().setUp()
        self.relay.need_code = True

    def make(self, token, code=None, name='Release crew'):
        return self.call('POST', '/v1/teams', {'name': name, 'code': code}, token)

    def test_no_team_without_a_code_and_one_code_starts_one_team(self):
        alex, sam = self.login(ALEX), self.login(SAM)
        self.assertTrue(self.ok('GET', '/v1/me', token=alex)['need_code'])
        self.assertEqual(self.make(alex)[1]['error'], 'need_code')
        self.assertEqual(self.make(alex, 'ZZZZZ')[1]['error'], 'bad_code')
        code = self.relay.new_codes(1, 'first batch')[0]
        self.assertRegex(code, '^[%s]{5}$' % relay_server.CODE_ALPHABET)
        status, team = self.make(alex, ' ' + code.lower() + ' ')                      # typed as people type
        self.assertEqual(status, 200, team)
        self.assertEqual(self.make(sam, code)[1]['error'], 'used_code')               # once
        kept = self.relay.codes()[0]
        self.assertEqual((kept['state'], kept['used_by'], kept['team'], kept['team_name'], kept['note']), ('used', ALEX, team['id'], 'Release crew', 'first batch'))

    def test_who_is_invited_by_the_admin_needs_no_code(self):
        alex = self.login(ALEX)
        team = self.make(alex, self.relay.new_codes(1)[0])[1]['id']
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [MIA]}, alex)
        mia = self.login(MIA)
        self.assertEqual(self.ok('POST', '/v1/teams/%s/join' % team, {}, mia)['me']['role'], 'member')
        self.assertEqual(self.make(mia)[1]['error'], 'need_code')                     # to start a team of her own she needs one

    def test_a_voided_code_starts_nothing_and_a_used_one_is_not_voided(self):
        alex, (a, b) = self.login(ALEX), self.relay.new_codes(2)
        self.relay.void_code(a)
        self.assertEqual(self.make(alex, a)[1]['error'], 'bad_code')
        self.assertEqual(self.make(alex, b)[0], 200)
        with self.assertRaises(relay_server.Refuse) as e:
            self.relay.void_code(b)
        self.assertEqual(e.exception.code, 'used_code')

    def test_guessing_is_counted_and_then_not_heard_at_all(self):
        alex, sam, good = self.login(ALEX), self.login(SAM), self.relay.new_codes(1)[0]
        for _ in range(5):
            self.assertEqual(self.make(alex, 'AAAAA')[1]['error'], 'bad_code')
        self.assertEqual(self.make(alex, good), (429, {'error': 'code_tries', 'message': 'Too many wrong codes. Try again in an hour.'}))
        self.assertEqual(self.make(sam, good)[0], 200)                                # another account is not held up by it

    def test_where_to_ask_for_a_code_is_said_by_the_relay_and_only_where_codes_are_asked_for(self):
        alex = self.login(ALEX)
        self.assertEqual(self.ok('GET', '/v1/me', token=alex)['signup'], '')        # none named: the app says to ask its operator
        self.relay.signup_url = 'https://example.com/codes'
        self.assertEqual(self.ok('GET', '/v1/me', token=alex)['signup'], 'https://example.com/codes')
        self.relay.need_code = False
        self.assertEqual(self.ok('GET', '/v1/me', token=alex)['signup'], '')

    def test_a_relay_that_asks_for_no_code_starts_teams_as_before(self):
        self.relay.need_code = False
        alex = self.login(ALEX)
        self.assertFalse(self.ok('GET', '/v1/me', token=alex)['need_code'])
        self.assertEqual(self.make(alex)[0], 200)

    def test_whoever_runs_the_relay_makes_and_lists_codes_by_command(self):
        made = json.loads(self.operator('--new-codes', '3', '--note', 'Reddit', '--json'))
        self.assertEqual(len(set(made)), 3)
        listed = self.operator('--codes')
        self.assertTrue(all(c in listed for c in made) and 'Reddit' in listed and '没用过' in listed)


class Logins(Case):
    def test_a_login_nobody_used_for_a_long_time_is_over(self):
        alex = self.login(ALEX)
        self.relay.rows('update sessions set used=?', time.time() - 89 * 86400)
        self.ok('GET', '/v1/me', token=alex)                                          # used: it goes on from today
        self.assertGreater(self.relay.row('select used from sessions')['used'], time.time() - 60)
        self.relay.rows('update sessions set used=?', time.time() - 91 * 86400)
        self.assertEqual(self.call('GET', '/v1/me', token=alex)[0], 401)
        self.assertIsNone(self.relay.row('select 1 from sessions'))
        self.assertEqual(self.ok('GET', '/v1/me', token=self.login(ALEX))['email'], ALEX)

    def test_an_account_switched_off_is_out_at_once_and_stays_out(self):
        team, t = self.team(MIA)
        self.relay.block(MIA, True)
        self.assertEqual(self.call('GET', '/v1/me', token=t['mia'])[0], 401)
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': MIA})[1]['error'], 'blocked')
        self.ok('GET', '/v1/me', token=t['alex'])
        self.relay.block(MIA, False)
        self.assertEqual(len(self.ok('GET', '/v1/teams/' + team, token=self.login(MIA))['members']), 2)       # still in her team

    def test_when_an_account_was_first_here_and_with_which_app(self):
        alex = self.login(ALEX)
        req = urllib.request.Request(self.base + '/v1/me', headers={'Authorization': 'Bearer ' + alex, 'X-Coteam3-App': '0.2.0'})
        urllib.request.urlopen(req, timeout=10).close()
        a = self.relay.row('select * from accounts where email=?', ALEX)
        self.assertEqual(a['app'], '0.2.0')
        self.assertLess(abs(a['first'] - time.time()), 30)
        self.assertEqual(self.relay.row('select count(*) n from active')['n'], 1)

    def test_an_app_that_says_its_protocol_is_known_by_it_not_by_its_version(self):
        alex = self.login(ALEX)

        def ask(headers):
            req = urllib.request.Request(self.base + '/v1/me', headers=dict(headers, Authorization='Bearer ' + alex))
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                with e:
                    return e.code
        # the first one given out is 0.0.1, below the 0.1.x of before user ids, which are still told to update
        self.assertEqual(ask({'X-Coteam3-App': '0.0.1', 'X-Coteam3-Protocol': '2'}), 200)
        self.assertEqual(ask({'X-Coteam3-App': '0.1.1'}), 426)
        self.assertEqual(ask({'X-Coteam3-App': '0.2.0'}), 200)
        self.assertEqual(ask({'X-Coteam3-App': '0.0.1', 'X-Coteam3-Protocol': '1'}), 426)
        self.relay.min_protocol = 3                     # the relay asks for more: an app that says less updates
        self.assertEqual(ask({'X-Coteam3-App': '0.0.1', 'X-Coteam3-Protocol': '2'}), 426)

    def test_an_app_older_than_the_relay_asks_for_is_told_to_update(self):
        alex = self.login(ALEX)
        self.assertEqual(self.ok('GET', '/v1/health')['min_app'], '0.2.0')          # never older than the first that knows user ids
        self.relay.min_app = '0.2.1'
        self.assertEqual(self.ok('GET', '/v1/health')['min_app'], '0.2.1')
        req = urllib.request.Request(self.base + '/v1/me', headers={'Authorization': 'Bearer ' + alex})       # one that says no version
        try:
            urllib.request.urlopen(req, timeout=10).close()
            status = 200
        except urllib.error.HTTPError as e:
            status, said = e.code, json.loads(e.read().decode('utf-8'))
        self.assertEqual((status, said['error'], said['min_app'], said['download']), (426, 'old_app', '0.2.1', self.relay.app_url))
        for app, want in (('0.2.0', 426), ('0.2.1', 200), ('0.3', 200), ('0.10.0', 200), ('nonsense', 426)):
            req = urllib.request.Request(self.base + '/v1/me', headers={'Authorization': 'Bearer ' + alex, 'X-Coteam3-App': app})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    got = r.status
            except urllib.error.HTTPError as e:
                with e:
                    got = e.code
            self.assertEqual(got, want, app)


class Kept(Case):
    def write(self, team, token, **files):
        return self.call('POST', '/v1/teams/%s/files' % team, {'put': {PAIR + k.replace('_', '-') + '.json': v for k, v in files.items()}}, token)

    def test_a_team_keeps_only_so_much_and_what_does_not_fit_is_not_written_in_part(self):
        team, t = self.team(MIA)
        self.assertEqual(self.write(team, t['alex'], meta={'id': 'p', 'from': A, 'to': M}, q_1=q(1))[0], 200)
        kept = self.relay.row('select bytes from teams')['bytes']
        self.assertEqual(kept, self.relay.row('select sum(length(body)) n from files')['n'])
        self.relay.team_bytes = kept + 3000
        status, said = self.write(team, t['alex'], q_2=q(2), q_3=q(3, '长' * 4000))
        self.assertEqual((status, said['error'], said['limit']), (413, 'team_full', kept + 3000))
        self.assertIsNone(self.relay.row("select 1 from files where path like '%q-2.json'"))                  # all of it or none
        self.assertEqual(self.write(team, t['alex'], q_1=q(1, '短'))[0], 200)                                   # smaller always fits
        self.assertEqual(self.write(team, t['alex'], q_2=q(2))[0], 200)
        self.ok('POST', '/v1/teams/%s/files' % team, {'remove': [PAIR + 'q-2.json']}, t['alex'])
        self.assertEqual(self.relay.row('select bytes from teams')['bytes'], self.relay.row('select sum(length(body)) n from files')['n'])

    def test_a_deleted_team_is_gone_with_all_it_kept_and_its_people_are_outside(self):
        team, t = self.team(MIA)
        self.write(team, t['alex'], meta={'id': 'p', 'from': A, 'to': M}, q_1=q(1, '只有我们知道的事'))
        with self.assertRaises(SystemExit) as e:                                      # not by a slip of the hand
            self.operator('--delete-team', team)
        self.assertIn('--confirm "Release crew"', str(e.exception))
        self.assertIsNotNone(self.relay.row('select 1 from teams'))
        self.assertIn('已删除', self.operator('--delete-team', team, '--confirm', 'Release crew'))
        for table in ('teams', 'members', 'files', 'invites'):
            self.assertIsNone(self.relay.row('select 1 from %s' % table), table)
        self.relay._keys.clear()
        self.assertEqual(self.call('GET', '/v1/teams/' + team, token=t['mia'])[1]['error'], 'not_member')
        self.assertEqual(self.ok('GET', '/v1/me', token=t['mia'])['teams'], [])

    def test_the_mails_of_a_day_are_counted_where_a_restart_does_not_forget_them(self):
        self.relay.limits['mail_day'] = (3, 86400)
        self.login(ALEX)
        self.login(MIA)
        again = relay_server.Relay(os.path.join(self.dir.name, 'relay.db'), self.mail, code_gap=0, limits={'mail_day': (3, 86400)})
        self.assertEqual((again.mailed(), again.mail_left()), (2, 1))
        again.login_start(SAM)
        with self.assertRaises(relay_server.Refuse) as e:
            again.login_start(BOSS)
        self.assertEqual(e.exception.code, 'mail_busy')
        again.db.close()
        self.assertEqual(self.relay.stats()['teams']['used_7d'], 0)                   # mails are not a team that was used

    def test_a_day_begins_where_the_relay_is_told(self):
        utc, beijing = relay_server.Relay(':memory:', self.mail), relay_server.Relay(':memory:', self.mail, tz_hours=8)
        at = calendar.timegm((2026, 12, 14, 17, 0, 0))          # 17:00 UTC: already the next day in Beijing
        self.assertEqual((utc.day_of(at), beijing.day_of(at)), ('2026-12-14', '2026-12-15'))
        self.assertEqual(beijing._between('teams', 'made', '2026-12-15'), 0)
        beijing.rows("insert into teams(id, name, made) values('a', 'A', ?)", at)
        self.assertEqual((beijing._between('teams', 'made', '2026-12-15'), beijing._between('teams', 'made', '2026-12-14')), (1, 0))
        utc.db.close()
        beijing.db.close()

    def test_a_database_from_before_all_this_opens_and_knows_its_accounts(self):
        path = os.path.join(self.dir.name, 'old.db')
        old = sqlite3.connect(path)
        old.executescript("""
            create table sessions(hash text primary key, email text, made real);
            create table teams(id text primary key, name text, made real, by text, rules text, seq integer, rev integer, key text, plan text default 'free', seats integer);
            create table members(team text, email text, slug text, name text, role text, joined real, device text, device_at real, primary key(team, email), unique(team, slug));
            insert into sessions values('h', 'alex.chen@example.com', 100);
            insert into members values('aaaaaaaaaaaa', 'mia.lin@example.com', 'mia-lin-example-com', 'Mia', 'admin', 200, '', 0);
        """)
        old.commit()
        old.close()
        relay = relay_server.Relay(path, self.mail)
        self.assertEqual({a['email']: a['first'] for a in relay.rows('select email, first from accounts')}, {ALEX: 100, MIA: 200})
        self.assertEqual(relay.codes(), [])
        relay.db.close()


class Requests(Case):
    def test_many_at_one_moment_are_all_answered(self):
        self.assertGreaterEqual(self.server.request_queue_size, 128)
        got, lock = [], threading.Lock()

        def ask():
            try:
                with urllib.request.urlopen(self.base + '/v1/health', timeout=10) as r:
                    out = r.status
            except Exception as e:                  # noqa: BLE001
                out = type(e).__name__
            with lock:
                got.append(out)
        threads = [threading.Thread(target=ask) for _ in range(120)]
        [x.start() for x in threads]
        [x.join() for x in threads]
        self.assertEqual(got, [200] * 120)

    def test_a_request_is_one_line_without_who_asked_or_what_was_said(self):
        lines = []
        self.relay.access_log = lines.append
        team, t = self.team(MIA)
        self.ok('POST', '/v1/teams/%s/files' % team, {'put': {PAIR + 'meta.json': {'id': 'p', 'from': A, 'to': M}, PAIR + 'q-1.json': q(1, '秘密')}}, t['alex'])
        self.ok('GET', '/v1/teams/%s/changes' % team, token=t['mia'])
        self.ok('GET', '/v1/health')
        self.call('DELETE', '/v1/teams/%s/members/%s' % (team, MIA), token=t['mia'])
        self.call('GET', '/v1/nothing/' + SAM)
        time.sleep(0.1)
        text = '\n'.join(lines)
        self.assertRegex(text, r'POST /v1/teams/:x/files 200 \d+ms')
        self.assertIn('DELETE /v1/teams/:x/members/:x 200', text)
        self.assertIn('GET (unknown) 404', text)
        for never in ('@', 'example', '秘密', 'changes', 'health', 'Bearer', team):
            self.assertNotIn(never, text)


class AdminCase(Case):
    def setUp(self):
        super().setUp()
        self.relay.admins = {BOSS}
        self.relay.app_url = 'https://coteam3.com'

    def admin(self, email=BOSS):
        self.ok('POST', '/v1/admin/login/start', {'email': email})
        self.mailed()
        return self.ok('POST', '/v1/admin/login/finish', {'email': email, 'code': self.code(email)})['token']

    def mailed(self):
        """The admin's code is mailed after the answer: wait for it."""
        if getattr(self.relay, 'mailing', None):
            self.relay.mailing.join(10)


class AdminLogin(AdminCase):
    def test_a_relay_with_no_admins_has_no_such_page(self):
        self.relay.admins = set()
        for method, path in (('GET', '/admin'), ('GET', '/v1/admin/overview'), ('POST', '/v1/admin/login/start')):
            self.assertEqual(self.call(method, path, {'email': BOSS} if method == 'POST' else None)[0], 404, path)

    def test_the_page_comes_with_what_keeps_it_to_itself(self):
        with urllib.request.urlopen(self.base + '/admin', timeout=10) as r:
            page, head = r.read().decode('utf-8'), r.headers
        self.assertIn('<title>', page)
        self.assertEqual(head['X-Frame-Options'], 'DENY')
        self.assertIn("default-src 'none'", head['Content-Security-Policy'])
        self.assertNotRegex(page, r'(src|href)="https?://')                           # it loads nothing from elsewhere

    def test_only_an_admin_gets_in_and_nobody_learns_who_is_one(self):
        sent = len(self.mail.sent)
        self.assertEqual(self.ok('POST', '/v1/admin/login/start', {'email': ALEX}), {'sent': True})          # the same answer, and no mail
        self.assertEqual(len(self.mail.sent), sent)
        self.assertEqual(self.call('POST', '/v1/admin/login/finish', {'email': ALEX, 'code': '123456'})[0], 400)
        boss = self.admin()
        self.assertIn('admin code', self.mail.sent[-1]['subject'])
        self.assertEqual(self.ok('GET', '/v1/admin/overview', token=boss)['today']['signups'], 0)
        self.assertEqual(self.call('GET', '/v1/admin/overview')[0], 401)
        self.assertEqual(self.call('GET', '/v1/admin/overview', token=self.login(ALEX))[0], 401)             # the app's login is not the page's
        self.assertEqual(self.call('GET', '/v1/me', token=boss)[0], 401)                                      # nor the other way round

    def test_the_admin_login_is_over_after_twelve_hours_and_when_the_admin_is_one_no_more(self):
        boss = self.admin()
        self.relay.rows('update admin_sessions set made=?', time.time() - 11 * 3600)
        self.ok('GET', '/v1/admin/status', token=boss)
        self.relay.rows('update admin_sessions set made=?', time.time() - 13 * 3600)
        self.assertEqual(self.call('GET', '/v1/admin/status', token=boss)[0], 401)
        boss = self.admin()
        self.relay.admins = {ALEX}
        self.assertEqual(self.call('GET', '/v1/admin/status', token=boss)[0], 401)
        self.relay.admins = {BOSS}
        self.ok('POST', '/v1/admin/logout', {}, boss)
        self.assertEqual(self.call('GET', '/v1/admin/status', token=boss)[0], 401)


class AdminWork(AdminCase):
    def setUp(self):
        super().setUp()
        self.relay.need_code = True
        self.boss = self.admin()

    def start_team(self, email=ALEX, note='Reddit', name='Release crew'):
        code = self.ok('POST', '/v1/admin/codes', {'n': 1, 'note': note}, self.boss)['codes'][0]
        token = self.login(email)
        return self.ok('POST', '/v1/teams', {'name': name, 'code': code}, token)['id'], token, code

    def test_codes_are_made_listed_voided_and_mailed(self):
        made = self.ok('POST', '/v1/admin/codes', {'n': 3, 'note': 'Reddit 第一批'}, self.boss)['codes']
        self.assertEqual(len(made), 3)
        self.ok('POST', '/v1/admin/codes/void', {'code': made[0]}, self.boss)
        self.relay.limits['mail_day'] = (len(self.mail.sent) + 2, 86400)
        status, said = self.call('POST', '/v1/admin/codes/send', {'emails': [ALEX, MIA, SAM]}, self.boss)
        self.assertEqual((status, said['error'], said['left']), (409, 'mail_left', 2))                         # all of them or none
        out = self.ok('POST', '/v1/admin/codes/send', {'emails': [ALEX, 'Mia.Lin@example.com', ALEX], 'note': '报名表'}, self.boss)
        self.assertEqual([e for e, c in out['sent']], [ALEX, MIA])
        mail = [m for m in self.mail.sent if m['to'] == MIA][-1]
        self.assertIn(dict(out['sent'])[MIA], mail['subject'])
        self.assertIn('https://coteam3.com', mail['text'])
        self.assertIn('up to 3 people', mail['text'])
        codes = {c['code']: c for c in self.ok('GET', '/v1/admin/codes', token=self.boss)['codes']}
        self.assertEqual(codes[made[0]]['state'], 'void')
        self.assertEqual((codes[dict(out['sent'])[MIA]]['sent_to'], codes[dict(out['sent'])[MIA]]['note']), (MIA, '报名表'))
        self.assertEqual(self.ok('GET', '/v1/admin/overview', token=self.boss)['mail']['left'], 0)
        self.assertEqual(self.ok('GET', '/v1/admin/overview', token=self.boss)['notes'], ['Reddit 第一批', '报名表'])

    def test_a_code_whose_mail_did_not_go_out_is_voided(self):
        self.mail.send = lambda *a: (_ for _ in ()).throw(OSError('no mail today'))
        out = self.ok('POST', '/v1/admin/codes/send', {'emails': [ALEX]}, self.boss)
        self.assertEqual((out['sent'], out['unmailed']), ([], [ALEX]))
        self.assertEqual([c['state'] for c in self.relay.codes()], ['void'])

    def test_teams_accounts_and_who_is_not_in_a_team_yet(self):
        team, alex, code = self.start_team()
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [MIA, SAM]}, alex)
        self.ok('POST', '/v1/teams/%s/join' % team, {}, self.login(MIA))
        self.login('walk.in@example.com')                                             # came by themselves, has no code
        self.ok('POST', '/v1/admin/codes/send', {'emails': ['got.code@example.com']}, self.boss)
        self.login('got.code@example.com')
        p = self.ok('GET', '/v1/admin/people', token=self.boss)
        t = p['teams'][0]
        self.assertEqual((t['name'], t['used'], t['seats'], t['code'], t['invited'], [m['role'] for m in t['members']]),
                         ('Release crew', 3, 3, code, [SAM], ['admin', 'member']))
        self.assertEqual({u['email']: u['role'] for u in p['users']}, {ALEX: 'admin', MIA: 'member'})
        self.assertEqual({w['email']: w['why'] for w in p['waiting']},
                         {SAM: 'invited', 'walk.in@example.com': 'no_code', 'got.code@example.com': 'code_sent'})
        self.assertIsNone([w for w in p['waiting'] if w['email'] == SAM][0]['first'])                         # never logged in

    def test_the_names_colleagues_see_are_listed_with_the_accounts(self):
        team, alex, code = self.start_team()                                          # gave no name: the one made of the address
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [MIA]}, alex)
        mia = self.login(MIA)
        self.ok('POST', '/v1/teams/%s/join' % team, {'name': '林米娅'}, mia)
        p = self.ok('GET', '/v1/admin/people', token=self.boss)
        self.assertEqual({u['email']: u['name'] for u in p['users']}, {ALEX: 'Alex Chen', MIA: '林米娅'})
        self.assertEqual([m['name'] for m in p['teams'][0]['members']], ['Alex Chen', '林米娅'])
        self.ok('PUT', '/v1/teams/%s/device' % team, {'device': 'mac-1', 'name': 'Mia <b>L</b>'}, mia)   # she writes another, in the app
        p = self.ok('GET', '/v1/admin/people', token=self.boss)
        self.assertEqual({u['email']: u['name'] for u in p['users']}[MIA], 'Mia <b>L</b>')             # as written: the page shows it as text
        self.assertNotIn('name', p['waiting'][0] if p['waiting'] else {})                              # who is in no team has none

    def test_a_team_is_given_more_room_an_admin_and_an_end(self):
        team, alex, _ = self.start_team()
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [MIA]}, alex)
        mia = self.login(MIA)
        self.ok('POST', '/v1/teams/%s/join' % team, {}, mia)
        self.assertEqual(self.call('PUT', '/v1/admin/teams/%s/seats' % team, {'seats': 1}, self.boss)[1]['error'], 'bad_seats')
        self.ok('PUT', '/v1/admin/teams/%s/seats' % team, {'seats': 5}, self.boss)
        self.assertEqual(self.ok('GET', '/v1/teams/' + team, token=alex)['seats'], 5)
        self.ok('PUT', '/v1/admin/teams/%s/admins' % team, {'email': MIA}, self.boss)
        self.assertEqual(self.ok('GET', '/v1/teams/' + team, token=mia)['me']['role'], 'admin')
        self.assertEqual(self.call('POST', '/v1/admin/teams/%s/delete' % team, {'name': 'release'}, self.boss)[1]['error'], 'bad_name')
        self.ok('POST', '/v1/admin/teams/%s/delete' % team, {'name': 'Release crew'}, self.boss)
        self.assertEqual(self.ok('GET', '/v1/admin/people', token=self.boss)['teams'], [])
        self.ok('POST', '/v1/admin/accounts/switch', {'email': ALEX, 'off': True}, self.boss)
        self.assertEqual(self.call('GET', '/v1/me', token=alex)[0], 401)
        self.ok('POST', '/v1/admin/accounts/switch', {'email': ALEX, 'off': False}, self.boss)
        log = [line['what'] for line in self.ok('GET', '/v1/admin/status', token=self.boss)['log']]
        for piece in ('may have 5 people', 'made %s an admin' % MIA, 'deleted team "Release crew"', 'switched off ' + ALEX, 'on again', 'made 1 invitation codes'):
            self.assertTrue(any(piece in line for line in log), piece)
        self.assertTrue(all(line['by'] == BOSS for line in self.ok('GET', '/v1/admin/status', token=self.boss)['log']))

    def test_how_far_the_teams_got_step_by_step_and_by_note(self):
        self.ok('POST', '/v1/admin/codes', {'n': 2, 'note': 'Reddit'}, self.boss)     # two more that nobody used
        team, alex, _ = self.start_team(note='Reddit')
        other, sam, _ = self.start_team(SAM, note='小红书', name='北岸')
        steps = lambda note='': dict(self.ok('GET', '/v1/admin/data?note=' + urllib.request.quote(note), token=self.boss)['steps'])
        self.assertEqual(steps(), {'opened': 0, 'applied': 0, 'codes': 4, 'teams': 2, 'invited': 0, 'joined': 0, 'asked': 0, 'answered': 0, 'stayed': 0})
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [MIA]}, alex)
        mia = self.login(MIA)
        self.ok('POST', '/v1/teams/%s/join' % team, {}, mia)
        files = '/v1/teams/%s/files' % team
        self.ok('POST', files, {'put': {PAIR + 'meta.json': {'id': 'p', 'from': A, 'to': M}, PAIR + 'q-1.json': q(1)}}, alex)
        self.assertEqual(steps('Reddit'), {'codes': 3, 'teams': 1, 'invited': 1, 'joined': 1, 'asked': 1, 'answered': 0, 'stayed': 0})
        self.ok('POST', files, {'put': {PAIR + 's.json': {'state': 'drafted'}, PAIR + 'a-1.json': q(1, '在', by=M)}}, mia)
        self.assertEqual(steps('Reddit')['answered'], 1)
        self.assertEqual(steps('小红书'), {'codes': 1, 'teams': 1, 'invited': 0, 'joined': 0, 'asked': 0, 'answered': 0, 'stayed': 0})
        # a week on: the team that had an answer in its second week stayed, the other did not
        self.relay.rows('update teams set made=made-?', 8 * 86400)
        self.assertEqual((steps('Reddit')['stayed'], steps('小红书')['stayed'], steps()['stayed']), (1, 0, 1))
        self.relay.rows('update usage set day=? where team=?', self.relay.day(3), team)                       # answered in its first week only
        self.assertEqual(steps('Reddit')['stayed'], 0)
        today = self.ok('GET', '/v1/admin/data?days=2', token=self.boss)['daily']
        self.assertEqual((len(today), today[0]['signups'], today[0]['teams'], today[1]['signups']), (2, 3, 0, 0))

    def test_how_the_relay_is(self):
        team, alex, _ = self.start_team()
        self.operator('--backup', os.path.join(self.dir.name, 'copy.db'))
        waits = threading.Thread(target=lambda: self.call('GET', '/v1/teams/%s/changes?since=99&rev=0&wait=2' % team, token=alex))
        waits.start()
        time.sleep(0.5)
        s = self.ok('GET', '/v1/admin/status', token=self.boss)
        waits.join()
        self.assertEqual((s['version'], s['online'], s['need_code'], s['team_mb']), (relay_server.VERSION, 1, True, 200))
        self.assertGreater(s['db_bytes'], 1000)
        self.assertLess(abs(s['backup_at'] - time.time()), 30)
        self.assertEqual(self.ok('GET', '/v1/admin/status', token=self.boss)['online'], 0)

    def test_nothing_the_page_is_given_says_what_anybody_wrote(self):
        team, alex, _ = self.start_team()
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [MIA]}, alex)
        mia = self.login(MIA)
        self.ok('POST', '/v1/teams/%s/join' % team, {}, mia)
        self.ok('POST', '/v1/teams/%s/files' % team, {'put': {PAIR + 'meta.json': {'id': 'p', 'from': A, 'to': M}, PAIR + 'q-1.json': q(1, '只有我们知道的事')}}, alex)
        for path in ('overview', 'codes', 'people', 'data', 'status'):
            status, out = self.call('GET', '/v1/admin/' + path, token=self.boss)
            self.assertEqual(status, 200, path)
            self.assertNotIn('只有我们知道的事', json.dumps(out, ensure_ascii=False), path)
            self.assertNotIn('q-1', json.dumps(out), path)


if __name__ == '__main__':
    unittest.main()
