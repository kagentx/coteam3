"""What one person cannot do to the relay alone, now that anyone can read its code: guess login codes for long, fill
the day's mail, tell an admin's address from another, hold all its connections, or learn from a team's history the
addresses of those invited."""
import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_relay import ALEX, MIA, SAM, Case, relay_server  # noqa: E402

BOSS = 'boss@example.com'


class Places(unittest.TestCase):
    def test_an_ipv6_address_counts_by_its_64_and_ipv4_as_it_is(self):
        self.assertEqual(relay_server.place('2001:db8:1:2:aaaa::1'), relay_server.place('2001:db8:1:2:bbbb::9'))
        self.assertNotEqual(relay_server.place('2001:db8:1:2::1'), relay_server.place('2001:db8:1:3::1'))
        self.assertEqual(relay_server.place('203.0.113.7'), '203.0.113.7')
        self.assertEqual(relay_server.place('::ffff:203.0.113.7'), '203.0.113.7')
        self.assertEqual(relay_server.place('not an address'), 'not an address')


class Guessing(Case):
    def start(self, email, ip='203.0.113.7'):
        return self.relay.login_start(email, ip)

    def test_wrong_codes_of_a_day_end_it_for_that_address_and_a_restart_does_not_forget(self):
        with mock.patch.object(relay_server, 'WRONG_DAY', 3), mock.patch.object(relay_server, 'CODE_TRIES', 2):
            for _ in range(2):                          # two codes, two wrong guesses... and a third
                self.start(MIA)
                for _ in range(2):
                    with self.assertRaises(relay_server.Refuse) as e:
                        self.relay.login_finish(MIA, '000000' if self.code(MIA) != '000000' else '111111', 'x')
                    if e.exception.code == 'wrong_today':
                        break
            self.relay.often = relay_server.Limiter()   # as after a restart: what is in memory is gone, not this
            with self.assertRaises(relay_server.Refuse) as e:
                self.start(MIA)
            self.assertEqual(e.exception.code, 'wrong_today')
            with self.assertRaises(relay_server.Refuse) as e:
                self.relay.login_finish(MIA, self.code(MIA))
            self.assertEqual(e.exception.code, 'wrong_today')
            self.start(SAM)                             # another address is not held up by it
            self.relay.login_finish(SAM, self.code(SAM))

    def test_wrong_codes_from_one_place_for_many_addresses_are_stopped_too(self):
        with mock.patch.object(relay_server, 'WRONG_IP', (2, 3600)):
            for who in (ALEX, MIA):
                self.start(who, '198.51.100.1')
                with self.assertRaises(relay_server.Refuse):
                    self.relay.login_finish(who, '000000' if self.code(who) != '000000' else '111111', '198.51.100.1')
            self.start(SAM, '198.51.100.1')
            with self.assertRaises(relay_server.Refuse) as e:
                self.relay.login_finish(SAM, self.code(SAM), '198.51.100.1')       # the right one, but not from there now
            self.assertEqual(e.exception.code, 'too_many')
            self.relay.login_finish(SAM, self.code(SAM), '198.51.100.2')

    def test_one_place_asks_for_so_many_codes_in_a_day(self):
        self.relay.limits['ip_codes_day'] = (2, 86400)
        self.start(ALEX)
        self.start(MIA)
        with self.assertRaises(relay_server.Refuse) as e:
            self.start(SAM)
        self.assertEqual(e.exception.code, 'too_many')
        self.start(SAM, '203.0.113.8')


class AdminAddresses(Case):
    def setUp(self):
        super().setUp()
        self.relay.admins = {BOSS}

    def test_an_admins_address_is_answered_as_any_other_also_when_no_mail_can_go(self):
        self.relay.limits['mail_day'] = (1, 86400)
        self.relay.count('', 'mail', 5)                                          # today's mail is spent
        self.assertEqual(self.relay.admin_start(ALEX, 'x'), {'sent': True})
        self.assertEqual(self.relay.admin_start(BOSS, 'x'), {'sent': True})     # no 503 that only an admin would get
        self.relay.mailing.join(10)

    def test_the_admin_code_is_mailed_after_the_answer(self):
        slow = threading.Event()
        real = self.mail.send
        self.mail.send = lambda *a: (slow.wait(5), real(*a))
        began = time.time()
        self.assertEqual(self.relay.admin_start(BOSS, 'x'), {'sent': True})
        self.assertLess(time.time() - began, 1)
        slow.set()
        self.relay.mailing.join(10)
        self.assertIn('admin code', self.mail.sent[-1]['subject'])


class Invitations(Case):
    def test_taken_back_and_invited_again_the_same_day_is_mailed_once(self):
        team, t = self.team()
        invites = '/v1/teams/%s/invites' % team
        for _ in range(3):
            self.ok('POST', invites, {'emails': [SAM]}, t['alex'])
            self.relay.uninvite(team, ALEX, SAM)
        self.assertEqual(len([m for m in self.mail.sent if m['to'] == SAM]), 1)

    def test_invitations_take_from_the_share_for_those_in_no_team(self):
        team, t = self.team()
        before = self.relay.mailed('mail_new')
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [SAM]}, t['alex'])
        self.assertEqual(self.relay.mailed('mail_new'), before + 1)

    def test_a_teams_name_in_the_mail_is_no_link(self):
        alex = self.login(ALEX)
        team = self.ok('POST', '/v1/teams', {'name': 'Pay at https://evil.example.com/x now'}, alex)['id']
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [SAM]}, alex)
        mail = [m for m in self.mail.sent if m['to'] == SAM][-1]
        for text in (mail['subject'], mail['text']):
            self.assertNotIn('https://', text)
            self.assertNotIn('evil.example.com', text)
            self.assertIn('evil[.]example[.]com', text)


class Often(Case):
    def test_codes_for_the_agent_program_so_many_an_hour(self):
        with mock.patch.object(relay_server, 'CONNECT_LIMIT', (2, 3600)):
            self.relay.connect_code(ALEX)
            self.relay.connect_code(ALEX)
            with self.assertRaises(relay_server.Refuse) as e:
                self.relay.connect_code(ALEX)
            self.assertEqual(e.exception.code, 'too_often')
            self.relay.connect_code(MIA)

    def test_what_was_written_down_so_many_batches_an_hour(self):
        team, t = self.team()
        with mock.patch.object(relay_server, 'EVENTS_LIMIT', (1, 3600)):
            self.relay.events_in(team, ALEX, [], '0.0.1')
            with self.assertRaises(relay_server.Refuse) as e:
                self.relay.events_in(team, ALEX, [], '0.0.1')
            self.assertEqual(e.exception.code, 'too_often')

    def test_one_account_holds_so_many_long_waits(self):
        team, t = self.team()
        with mock.patch.object(relay_server, 'WAITERS', 1):
            held = threading.Thread(target=self.relay.changes, args=(team, ALEX, 10 ** 9, -1, 2), daemon=True)
            held.start()
            time.sleep(0.3)
            with self.assertRaises(relay_server.Refuse) as e:
                self.relay.changes(team, ALEX, 10 ** 9, -1, 2)
            self.assertEqual(e.exception.code, 'too_many_waits')
            self.assertEqual(self.relay.changes(team, ALEX, 10 ** 9, -1, 0)['files'], [])     # not waiting: answered
            held.join(5)
            calls = threading.Thread(target=self.relay.mac_calls, args=(team, ALEX, 2), daemon=True)
            calls.start()
            time.sleep(0.3)
            with self.assertRaises(relay_server.Refuse):
                self.relay.mac_calls(team, ALEX, 2)
            calls.join(5)

    def test_a_connection_that_says_nothing_is_closed(self):
        self.assertEqual(relay_server.handler(self.relay).timeout, 60)


class History(Case):
    def test_members_read_who_was_invited_by_name_and_admins_by_address(self):
        team, t = self.team(MIA)
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [SAM]}, t['alex'])
        whom = lambda who: [r['whom'] for r in self.ok('GET', '/v1/teams/%s/log' % team, token=t[who])['log'] if r['what'] == 'invited']
        self.assertEqual(whom('alex'), [SAM, MIA])
        self.assertEqual(whom('mia'), ['Sam Wu', MIA])                 # Mia is in the team: her address is no secret to it


if __name__ == '__main__':
    unittest.main()
