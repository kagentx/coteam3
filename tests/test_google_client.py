"""The team's Google connection: a client file is checked before it is shared, so that a wrong one is said to the
admin who puts it there, and not later to each member who clicks "connect"."""
import base64
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flow import ALEX, MIA, Fixture  # noqa: E402

from coteam3 import app as core, google  # noqa: E402


def landed(url):
    """What urllib.request.urlopen gives for Google's consent page, as far as check_client looks at it."""
    r = mock.MagicMock()
    r.__enter__.return_value = r
    r.geturl.return_value = url
    return r


def error_page(reason):
    """Google's error page, its reason the first field of `authError` (as Google sent it on 12-18)."""
    raw = b'\n' + bytes([len(reason)]) + reason.encode() + b'\x12\x05other'
    return 'https://accounts.google.com/signin/oauth/error?authError=' + base64.urlsafe_b64encode(raw).decode().rstrip('=')


def client_file(kind, cid='1-abc.apps.googleusercontent.com'):
    return json.dumps({kind: {'client_id': cid, 'client_secret': 'GOCSPX-x', 'project_id': 'p'}})


class CheckClient(unittest.TestCase):
    def check(self, url):
        with mock.patch('urllib.request.urlopen', return_value=landed(url)):
            return google.check_client('1-abc.apps.googleusercontent.com', 'http://127.0.0.1:55278/index.html')

    def test_the_sign_in_page_is_no_complaint(self):
        self.assertEqual(self.check('https://accounts.google.com/v3/signin/identifier?opparams=x'), '')

    def test_the_reason_on_the_error_page(self):
        self.assertEqual(self.check(error_page('redirect_uri_mismatch')), 'redirect_uri_mismatch')
        self.assertEqual(self.check(error_page('invalid_client')), 'invalid_client')
        self.assertEqual(self.check('https://accounts.google.com/signin/oauth/error?authError=%%%'), 'error')

    def test_google_not_reached(self):
        with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError('offline')):
            with self.assertRaises(google.GoogleError):
                google.check_client('x', 'http://127.0.0.1/index.html')

    def test_kind(self):
        self.assertEqual(google.kind_of(json.loads(client_file('installed'))), 'installed')
        self.assertEqual(google.kind_of(json.loads(client_file('web'))), 'web')
        self.assertEqual(google.kind_of({'client_id': 'x'}), '')


class Shared(Fixture):
    def setUp(self):
        super().setUp()
        self.alex = self.person(ALEX)

    def put(self, text, google_says=''):
        with mock.patch.object(google, 'check_client', return_value=google_says) as asked:
            out = self.alex.team_google_file({'text': text, 'origin': 'http://127.0.0.1:55278'})
        return out, asked

    def test_a_web_application_client_is_not_shared(self):
        (status, out), asked = self.put(client_file('web'))
        self.assertEqual(status, 400)
        self.assertIn('网页应用', out['error'])
        self.assertIn('桌面应用', out['error'])
        asked.assert_not_called()                       # said from the file alone
        self.assertFalse(self.alex.team_view()['google']['shared'])

    def test_one_google_does_not_know_is_not_shared(self):
        (status, out), asked = self.put(client_file('installed'), 'invalid_client')
        self.assertEqual(status, 400)
        self.assertIn('没有这个客户端', out['error'])
        self.assertEqual(asked.call_args[0], ('1-abc.apps.googleusercontent.com', 'http://127.0.0.1:55278/index.html'))
        self.assertFalse(self.alex.team_view()['google']['shared'])

    def test_a_desktop_client_is_checked_and_shared_in_one_click(self):
        (status, out), _ = self.put(client_file('installed'))
        self.assertEqual(status, 200, out)
        self.assertIn('已共用给团队', out['message'])
        self.assertEqual(self.alex.team_view()['google'], {'local': True, 'shared': True, 'same': True, 'kind': 'installed'})
        mia = self.person(MIA)                           # a member has it, and can connect with it
        self.all(self.alex, mia)
        self.assertEqual((mia.state()['google']['client'], mia.state()['google']['kind']), (True, 'installed'))

    def test_shared_when_google_cannot_be_reached_and_said_so(self):
        with mock.patch.object(google, 'check_client', side_effect=google.GoogleError('连不上 Google：offline')):
            status, out = self.alex.team_google_file({'text': client_file('installed'), 'origin': 'https://app.coteam3.com'})
        self.assertEqual(status, 200, out)
        self.assertIn('没能去 Google 检查', out['message'])
        self.assertTrue(self.alex.team_view()['google']['shared'])

    def test_checked_against_this_computer_whatever_page_asked(self):
        with mock.patch.object(google, 'check_client', return_value='') as asked:
            self.alex.team_google_file({'text': client_file('installed'), 'origin': 'https://app.coteam3.com'})
        self.assertEqual(asked.call_args[0][1], 'http://127.0.0.1/index.html')

    def test_only_an_admin(self):
        mia = self.person(MIA)
        self.assertEqual(mia.team_google_file({'text': client_file('installed')})[0], 403)

    def test_a_web_client_shared_before_is_told_to_everyone(self):
        """A team that shared a "Web application" client before this check: the members' page knows it is one."""
        self.alex._secret('google-client.json').write(json.loads(client_file('web')))
        self.assertEqual(self.alex.team_share({'what': 'google'})[0], 200)
        mia = self.person(MIA)
        self.all(self.alex, mia)
        self.assertEqual(self.alex.team_view()['google']['kind'], 'web')
        self.assertEqual(mia.state()['google']['kind'], 'web')

    def test_the_console_pages_open(self):
        for step in ('project', 'apis', 'audience', 'client'):
            status, out = self.alex.open_page({'kind': 'google-' + step, 'address_only': True})
            self.assertEqual((status, out['url']), (200, google.CONSOLE[step]))
        self.assertIn('gmail.googleapis.com', google.CONSOLE['apis'])
        self.assertIn('drive.googleapis.com', google.CONSOLE['apis'])     # the sheets reader lists files with Drive
        self.assertEqual(self.alex.open_page({'kind': 'google-elsewhere', 'address_only': True})[0], 400)

    def test_a_member_who_did_not_get_through_is_told_why(self):
        self.put(client_file('installed'))
        status, out = self.alex.google_start({'origin': 'http://127.0.0.1:55278', 'service': 'gmail'})
        self.assertEqual(status, 200, out)
        state = dict(p.split('=', 1) for p in out['url'].split('?', 1)[1].split('&'))['state']
        status, out = self.alex.google_finish({'state': state, 'error': 'access_denied'})
        self.assertEqual(status, 400)
        self.assertIn('测试用户', out['error'])


class Page(unittest.TestCase):
    def test_the_steps_and_no_address_to_register(self):
        with open(os.path.join(os.path.dirname(core.__file__), 'static', 'index.html'), encoding='utf-8') as f:
            page = f.read()
        for step in ('project', 'apis', 'audience', 'client'):
            self.assertIn("go('" + step + "')", page)
        self.assertIn('data-kind="google-\' + step', page)
        self.assertIn('检查并共用给团队', page)
        self.assertNotIn('回跳地址要登记', page)
        self.assertNotIn('data-do="share-google"', page)


if __name__ == '__main__':
    unittest.main()
