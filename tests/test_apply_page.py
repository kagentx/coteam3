"""Asking for an invitation code from the app: in no team, the core says where its
person is with a code of their own, asks the relay for one, and sees it come; what the relay refuses is said in the
person's language."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flow import ALEX, MIA, SAM, Fixture  # noqa: E402
from coteam3 import lang  # noqa: E402


class AskFromTheApp(Fixture):
    def setUp(self):
        super().setUp()
        self.relay.need_code = True

    def one(self, email=ALEX):
        app = self.computer(email)
        self.assertEqual(self.login(app, email)[1], {'ok': True, 'team': None})
        return app

    def test_the_code_comes_at_once_and_starts_the_team(self):
        app = self.one()
        self.assertEqual(app.state()['apply'], {'state': 'none', 'seats': 3})
        self.assertEqual(app.apply_code({'mac': 'as', 'people': '3', 'role': 'lead', 'why': '同事老来问我进度'}), (200, {'ok': True}))
        mine = app.state()['apply']
        self.assertEqual((mine['state'], mine['seats']), ('got', 3))
        self.assertEqual(tuple(self.relay.row('select mac, people, role, why, lang from asks where email=?', ALEX)),
                         ('as', '3', 'lead', '同事老来问我进度', 'zh'))
        status, out = app.create_team({'name': 'Release crew', 'code': mine['code']})
        self.assertEqual(status, 200, out)
        self.assertEqual(app.state()['stage'], 'in')

    def test_who_waits_sees_the_code_come_without_logging_in_again(self):
        self.relay.set_apply(True, 0)                                                 # none to give today
        app = self.one()
        app.apply_code({'mac': 'as', 'people': '1'})
        self.assertEqual(app.state()['apply'], {'state': 'waiting', 'why': 'full', 'seats': 3})
        code = self.relay.send_codes([ALEX])['sent'][0][1]                            # whoever runs the relay sends one
        self.assertEqual(app.state()['apply']['state'], 'waiting')                    # asked a moment ago: not asked again yet
        app._mine_at -= 61
        self.assertEqual(app.state()['apply'], {'state': 'got', 'code': code, 'seats': 3})

    def test_without_an_apple_silicon_mac_one_waits_to_be_approved(self):
        app = self.one()
        app.apply_code({'mac': 'none', 'people': '4'})
        self.assertEqual(app.state()['apply'], {'state': 'waiting', 'why': 'approve', 'seats': 3})

    def test_the_code_is_mailed_when_asked_and_a_third_time_is_said_plainly(self):
        app = self.one()
        self.assertIn('没有邀请码', app.apply_mail({})[1]['error'])
        app.apply_code({'mac': 'as', 'people': '3'})
        code = app.state()['apply']['code']
        self.assertEqual(app.apply_mail({}), (200, {'ok': True}))
        self.assertIn(code, [m for m in self.mail.sent if m['to'] == ALEX][-1]['subject'])
        app.apply_mail({})
        self.assertIn('已经发过了', app.apply_mail({})[1]['error'])

    def test_what_is_refused_is_said_in_words(self):
        app = self.one()
        self.assertIn('两道题都要选一个', app.apply_code({'mac': 'as'})[1]['error'])
        self.relay.limits['mail_new'] = (self.relay.mailed('mail_new'), 86400)        # the newcomers' share of today's mails is used up
        other = self.computer(SAM)
        self.assertIn('今天申请的人太多', other.login_start({'email': SAM, 'relay': self.url})[1]['error'])
        with mock.patch.object(app, 'lang', return_value='en'):
            lang.within(app)
            self.addCleanup(lang.within, None)
            self.assertEqual(app.apply_code({'mac': 'as'})[1]['error'], 'Please answer both questions')

    def test_a_relay_that_gives_no_codes_says_nothing_of_asking(self):
        self.relay.need_code = False
        app = self.one(MIA)
        self.assertIsNone(app.state()['apply'])
        self.assertIn('不用邀请码', app.apply_code({'mac': 'as', 'people': '3'})[1]['error'])

    def test_not_logged_in_nothing_is_asked(self):
        app = self.computer(ALEX)
        self.assertEqual(app.apply_code({'mac': 'as', 'people': '3'})[0], 400)
        self.assertEqual(app.apply_mail({})[0], 400)


if __name__ == '__main__':
    unittest.main()
