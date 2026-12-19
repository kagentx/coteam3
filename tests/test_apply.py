"""Asking for an invitation code: who has an Apple silicon Mac gets one at once, so
many a day; who found none left gets theirs on a later day by mail; the others wait for whoever runs the relay. And
the share of a day's mails that is kept for those who are in teams."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_relay_official import ALEX, BOSS, MIA, SAM, AdminCase, relay_server  # noqa: E402

LIN, OMAR = 'lin@example.com', 'omar@example.com'


class Apply(AdminCase):
    def setUp(self):
        super().setUp()
        self.relay.need_code = True
        self.boss = self.admin()

    def ask(self, token, mac='as', people='3', **more):
        return self.ok('POST', '/v1/apply', dict({'mac': mac, 'people': people}, **more), token)

    def mine(self, token):
        said = self.ok('GET', '/v1/me', token=token)['apply']
        self.assertEqual(said.pop('seats'), 3)                                        # how many the team it starts may have
        return said

    def to(self, email):
        return [m for m in self.mail.sent if m['to'] == email]

    def a_day_later(self):
        """What was asked and given today was asked and given yesterday."""
        self.relay.rows('update asks set at=at-86400, sent_at=sent_at-86400')

    def test_with_an_apple_silicon_mac_the_code_comes_at_once_and_starts_a_team(self):
        alex = self.login(ALEX)
        self.assertEqual(self.mine(alex), {'state': 'none'})
        got = self.ask(alex, role='lead', why='  同事老来问我进度  ', lang='zh')
        self.assertEqual(got['state'], 'got')
        self.assertEqual(len(self.to(ALEX)), 1)                                       # the login code and nothing else: it is on the page
        self.assertEqual(self.ask(alex, mac='none', people='1'), got)                 # asked again: the same, nothing changed
        self.assertEqual(self.mine(alex), got)
        code = [c for c in self.relay.codes() if c['code'] == got['code']][0]
        self.assertEqual((code['note'], code['sent_to'], code['state']), (relay_server.APPLY_NOTE, ALEX, 'new'))
        self.ok('POST', '/v1/teams', {'name': 'Release crew', 'code': got['code']}, alex)
        self.assertEqual(self.mine(alex), {'state': 'used'})
        self.assertEqual(self.ask(alex), {'state': 'used'})                           # one asking for each account
        self.assertEqual(len(self.relay.codes()), 1)

    def test_a_code_sent_by_whoever_runs_the_relay_is_theirs_without_asking(self):
        sent = dict(self.ok('POST', '/v1/admin/codes/send', {'emails': [MIA]}, self.boss)['sent'])[MIA]
        self.assertEqual(self.mine(self.login(MIA)), {'state': 'got', 'code': sent})

    def test_when_the_days_codes_are_gone_the_next_gets_theirs_a_day_later_by_mail(self):
        self.assertEqual(self.ok('PUT', '/v1/admin/apply', {'auto': True, 'per_day': 1}, self.boss)['per_day'], 1)
        alex, mia, sam = self.login(ALEX), self.login(MIA), self.login(SAM)
        self.assertEqual(self.ask(alex)['state'], 'got')
        self.assertEqual(self.ask(mia, lang='zh'), {'state': 'waiting', 'why': 'full'})
        self.assertEqual(self.ask(sam), {'state': 'waiting', 'why': 'full'})
        self.relay.rows('update asks set at=at+1 where email=?', SAM)                 # Sam asked after Mia
        self.assertEqual(self.relay.fill(), 0)                                        # the same day: nothing more
        self.assertEqual(self.ok('GET', '/v1/admin/overview', token=self.boss)['apply'], {'auto': True, 'per_day': 1, 'given': 1, 'waiting': 2})
        self.a_day_later()
        self.assertEqual(self.relay.fill(), 1)                                        # one a day: the earliest
        got = self.mine(mia)
        self.assertEqual(got['state'], 'got')
        mail = self.to(MIA)[-1]
        self.assertIn(got['code'], mail['subject'])
        self.assertIn('filled in for you', mail['text'])                              # she asked in Chinese: mails are in English all the same
        self.assertIn('https://coteam3.com', mail['text'])
        self.assertEqual(self.mine(sam), {'state': 'waiting', 'why': 'full'})
        self.assertEqual(self.relay.fill(), 0)
        self.a_day_later()
        self.assertEqual(self.relay.fill(), 1)
        self.assertIn('filled in for you', self.to(SAM)[-1]['text'])
        self.assertEqual(self.relay.fill(), 0)

    def test_who_asks_today_comes_after_those_who_waited(self):
        self.ok('PUT', '/v1/admin/apply', {'auto': True, 'per_day': 1}, self.boss)
        self.ask(self.login(ALEX))
        mia = self.login(MIA)
        self.ask(mia)
        self.a_day_later()
        self.assertEqual(self.relay.fill(), 1)                                        # today's one went to Mia, who waited
        self.assertEqual(self.ask(self.login(SAM)), {'state': 'waiting', 'why': 'full'})

    def test_a_code_that_could_not_be_mailed_is_tried_again(self):
        self.ok('PUT', '/v1/admin/apply', {'auto': True, 'per_day': 1}, self.boss)
        self.ask(self.login(ALEX))
        mia = self.login(MIA)
        self.ask(mia)
        self.a_day_later()
        send, self.mail.send = self.mail.send, lambda *a: (_ for _ in ()).throw(OSError('no mail today'))
        self.assertEqual(self.relay.fill(), 0)
        self.assertEqual(self.mine(mia), {'state': 'waiting', 'why': 'full'})
        self.assertEqual([c['state'] for c in self.relay.codes() if c['sent_to'] == MIA], ['void'])
        self.mail.send = send
        self.assertEqual(self.relay.fill(), 1)
        self.assertEqual(self.mine(mia)['state'], 'got')

    def test_without_such_a_mac_one_waits_for_whoever_runs_the_relay_who_is_told_once_a_day(self):
        omar, lin = self.login(OMAR), self.login(LIN)
        before = len(self.to(BOSS))
        self.assertEqual(self.ask(omar, mac='none', people='1'), {'state': 'waiting', 'why': 'approve'})
        self.assertEqual(self.ask(lin, mac='intel', people='4', role='solo', why='x' * 900), {'state': 'waiting', 'why': 'approve'})
        told = self.to(BOSS)[before:]
        self.assertEqual(len(told), 1)                                                # once, not for each
        self.assertIn('1 个人', told[0]['subject'])
        self.a_day_later()
        self.assertEqual(self.relay.fill(), 0)                                        # never by itself
        waiting = {w['email']: w for w in self.ok('GET', '/v1/admin/people', token=self.boss)['waiting']}
        self.assertEqual(waiting[OMAR]['why'], 'ask_approve')
        self.assertEqual({k: waiting[LIN]['ask'][k] for k in ('mac', 'people', 'role')}, {'mac': 'intel', 'people': '4', 'role': 'solo'})
        self.assertEqual(len(waiting[LIN]['ask']['text']), relay_server.APPLY_TEXT)
        code = dict(self.ok('POST', '/v1/admin/codes/send', {'emails': [OMAR]}, self.boss)['sent'])[OMAR]
        self.assertEqual(self.mine(omar), {'state': 'got', 'code': code})
        waiting = {w['email']: w['why'] for w in self.ok('GET', '/v1/admin/people', token=self.boss)['waiting']}
        self.assertEqual((waiting[OMAR], waiting[LIN]), ('code_sent', 'ask_approve'))
        self.assertEqual(self.relay.row('select how from asks where email=?', OMAR)['how'], 'operator')

    def test_given_by_hand_nobody_gets_one_by_itself(self):
        self.assertEqual(self.ok('PUT', '/v1/admin/apply', {'auto': False, 'per_day': 5}, self.boss)['auto'], False)
        alex = self.login(ALEX)
        self.assertEqual(self.ask(alex), {'state': 'waiting', 'why': 'approve'})
        self.a_day_later()
        self.assertEqual(self.relay.fill(), 0)
        self.ok('PUT', '/v1/admin/apply', {'auto': True, 'per_day': 5}, self.boss)    # by itself again: he waits for a day with one left
        self.assertEqual(self.mine(alex), {'state': 'waiting', 'why': 'full'})
        self.assertEqual(self.relay.fill(), 1)
        self.assertTrue(any('codes for those who ask' in line['what'] for line in self.ok('GET', '/v1/admin/status', token=self.boss)['log']))

    def test_what_is_asked_has_to_be_one_of_the_answers(self):
        alex = self.login(ALEX)
        for body in ({'mac': 'm5', 'people': '3'}, {'mac': 'as', 'people': 3}, {'mac': 'as'}, {}):
            self.assertEqual(self.call('POST', '/v1/apply', body, alex)[1]['error'], 'bad_apply', body)
        self.assertEqual(self.ask(alex, role='king', lang='fr')['state'], 'got')      # what is not known is left empty
        self.assertEqual(tuple(self.relay.row('select role, lang from asks where email=?', ALEX)), ('', ''))
        for body in ({'auto': 'yes', 'per_day': 5}, {'auto': True, 'per_day': -1}, {'auto': True, 'per_day': 501}, {'auto': True, 'per_day': True}, {'auto': True}):
            self.assertEqual(self.call('PUT', '/v1/admin/apply', body, self.boss)[1]['error'], 'bad_apply', body)
        self.assertEqual(self.call('POST', '/v1/apply', {'mac': 'as', 'people': '3'})[0], 401)

    def test_a_relay_that_asks_for_no_code_has_none_to_ask_for(self):
        self.relay.need_code = False
        alex = self.login(ALEX)
        self.assertNotIn('apply', self.ok('GET', '/v1/me', token=alex))
        self.assertEqual(self.call('POST', '/v1/apply', {'mac': 'as', 'people': '3'}, alex)[1]['error'], 'no_codes')
        self.assertEqual(self.relay.fill(), 0)

    def test_the_code_is_mailed_to_its_owner_when_asked_and_not_again_and_again(self):
        alex = self.login(ALEX)
        self.assertEqual(self.call('POST', '/v1/apply/mail', {}, alex)[1]['error'], 'no_code')
        code = self.ask(alex)['code']
        self.ok('POST', '/v1/apply/mail', {}, alex)
        self.assertIn(code, self.to(ALEX)[-1]['subject'])
        self.assertNotIn('on the web', self.to(ALEX)[-1]['text'])                     # this relay serves no page for a browser
        self.ok('POST', '/v1/apply/mail', {}, alex)
        self.assertEqual(self.call('POST', '/v1/apply/mail', {}, alex)[0], 429)

    def test_the_steps_begin_with_who_came_and_who_asked(self):
        self.ask(self.login(ALEX))
        self.ask(self.login(OMAR), mac='none')
        self.login(LIN)                                                               # came and did not ask
        steps = lambda note='': dict(self.ok('GET', '/v1/admin/data?note=' + note, token=self.boss)['steps'])
        self.assertEqual((steps()['opened'], steps()['applied'], steps()['codes']), (3, 2, 1))
        self.assertNotIn('opened', steps('Reddit'))                                   # the codes of another note were not asked for
        self.relay.need_code = False
        self.assertNotIn('opened', steps())


class MailShare(AdminCase):
    """Of a day's mails, so many at most go to people who are in no team: those in teams still log in."""

    def setUp(self):
        super().setUp()
        self.relay.need_code = True

    def test_many_newcomers_do_not_use_up_what_members_log_in_with(self):
        alex = self.login(ALEX)
        team = self.ok('POST', '/v1/teams', {'name': 'Release crew', 'code': self.relay.new_codes(1)[0]}, alex)['id']
        self.ok('POST', '/v1/teams/%s/invites' % team, {'emails': [MIA]}, alex)
        self.relay.limits['mail_new'] = (self.relay.mailed('mail_new'), 86400)        # the newcomers' share is used up
        status, said = self.call('POST', '/v1/login/start', {'email': LIN})
        self.assertEqual((status, said['error']), (503, 'mail_busy_new'))
        self.ok('POST', '/v1/login/start', {'email': ALEX})                           # a member
        self.ok('POST', '/v1/login/start', {'email': MIA})                            # invited: as good as in
        self.assertEqual(self.relay.mail_left(True), 0)
        self.assertIsNone(self.relay.mail_left())
        self.relay.limits['mail_new'] = (self.relay.mailed('mail_new') + 1, 86400)
        self.ok('POST', '/v1/login/start', {'email': LIN})                            # asking again need not wait: no code had gone out

    def test_the_whole_days_mails_stop_everybody(self):
        self.login(ALEX)                                                              # one mail went out
        self.relay.limits['mail_new'] = (50, 86400)
        self.relay.limits['mail_day'] = (self.relay.mailed(), 86400)
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': LIN})[1]['error'], 'mail_busy')
        self.assertEqual(self.relay.mail_left(True), 0)

    def test_a_mail_that_did_not_go_out_is_not_counted(self):
        self.mail.send = lambda *a: (_ for _ in ()).throw(OSError('no mail today'))
        self.assertEqual(self.call('POST', '/v1/login/start', {'email': LIN})[1]['error'], 'mail_failed')
        self.assertEqual((self.relay.mailed(), self.relay.mailed('mail_new')), (0, 0))


if __name__ == '__main__':
    unittest.main()
