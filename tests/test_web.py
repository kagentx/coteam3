"""Co Team 3 in a browser (relay/web.py): the page served by the relay, a browser that logs in with a cookie, and
people on Macs on the other side of the same relay."""
import http.client
import json
import os
import re
import sys
import time
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, os.path.join(ROOT, 'tests'))
from test_flow import ALEX, MIA, SAM, Fixture  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, 'relay'))
import server as relay_server  # noqa: E402
import web  # noqa: E402
from coteam3 import app as app_module  # noqa: E402


class Browser:
    """One browser: keeps its cookies, says where its page is from, as a browser does."""

    def __init__(self, port, host=None, https=False):
        self.port, self.host, self.https = port, host or '127.0.0.1:%d' % port, https
        self.jar, self.raw = {}, []          # raw: every Set-Cookie it was sent

    def ask(self, method, path, body=None, origin=True, kind='application/json', cookies=True):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        headers = {'Host': self.host}
        if self.https:
            headers['X-Forwarded-Proto'] = 'https'
        if cookies and self.jar:
            headers['Cookie'] = '; '.join('%s=%s' % kv for kv in self.jar.items())
        data = None
        if method == 'POST':
            data = json.dumps(body or {}).encode('utf-8')
            headers['Content-Type'] = kind
            if origin is True:
                headers['Origin'] = '%s://%s' % ('https' if self.https else 'http', self.host)
            elif origin:
                headers['Origin'] = origin
        c.request(method, path, data, headers)
        r = c.getresponse()
        text = r.read()
        for v in r.headers.get_all('Set-Cookie') or []:
            self.raw.append(v)
            name, _, rest = v.partition('=')
            value = rest.split(';')[0]
            if 'Max-Age=0' in v:
                self.jar.pop(name, None)
            else:
                self.jar[name] = value
        c.close()
        out = json.loads(text) if r.headers.get('Content-Type', '').startswith('application/json') else text.decode('utf-8')
        return r.status, out, r.headers

    def get(self, what):
        return self.ask('GET', '/api/' + what)[:2]

    def post(self, what, body=None, **kw):
        return self.ask('POST', '/api/' + what, body, **kw)[:2]


class Case(Fixture):
    def setUp(self):
        super().setUp()
        self.web = web.Web(self.relay, relay_server, os.path.join(self.tmp.name, 'web'))
        self.web.background = False              # the tests look for every core themselves
        self.relay.web = self.web
        self.addCleanup(self.web.close)
        self.port = self.server.server_address[1]

    def browser(self, **kw):
        return Browser(self.port, **kw)

    def web_login(self, b, email):
        self.assertEqual(b.post('login-start', {'email': email})[0], 200)
        status, out = b.post('login-finish', {'code': self.code(email)})
        self.assertEqual(status, 200, out)
        return out

    def core(self, email):
        """The core here for the browser that logged in as `email`."""
        found = [a for k, a in self.web.apps.items() if k.startswith('u') and a.cfg.get('email') == email]
        self.assertEqual(len(found), 1)
        return found[0]

    def device(self, email):
        return self.relay.row('select device from members where email=?', email)['device']


class Page(Case):
    def test_the_page_runs_its_own_script_only(self):
        status, html, headers = self.browser().ask('GET', '/')
        self.assertEqual(status, 200)
        policy = headers['Content-Security-Policy']
        nonce = re.search(r"script-src 'nonce-([^']+)'", policy).group(1)
        self.assertIn('<script nonce="%s">' % nonce, html)
        self.assertNotIn('unsafe-inline', policy.split('script-src')[1].split(';')[0])
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotEqual(nonce, re.search(r"'nonce-([^']+)'", self.browser().ask('GET', '/')[2]['Content-Security-Policy']).group(1))

    def test_the_apps_relay_is_where_it_was(self):
        b = self.browser()
        self.assertEqual(b.ask('GET', '/v1/health')[1]['ok'], True)
        self.assertEqual(b.ask('GET', '/quick')[0], 404)
        self.assertEqual(b.ask('GET', '/admin')[0], 404)       # no --admins: no such page, with a page for browsers or not

    def test_a_browser_logs_in_with_a_cookie_its_script_cannot_read(self):
        self.person(ALEX)
        self.assertEqual(self.admin.invite({'emails': [MIA]})[0], 200)
        b = self.browser(https=True)
        self.assertEqual(b.get('state')[1]['stage'], 'login')
        self.assertTrue(b.get('state')[1]['web'])
        self.web_login(b, MIA)
        cookie = [c for c in b.raw if c.startswith('ct3=') and 'Max-Age=0' not in c][-1]
        for part in ('HttpOnly', 'SameSite=Lax', 'Secure', 'Path=/'):
            self.assertIn(part, cookie)
        state = b.get('state')[1]
        self.assertEqual((state['stage'], state['web'], state['mac']), ('in', True, False))
        self.assertNotIn('ct3pre', b.jar)
        self.assertEqual(self.device(MIA), '')               # logging in in a browser says no computer

    def test_no_secure_cookie_where_the_page_is_not_over_https(self):
        b = self.browser()
        b.get('state')
        self.assertNotIn('Secure', b.raw[-1])


class Guarded(Case):
    def setUp(self):
        super().setUp()
        self.person(ALEX)
        self.assertEqual(self.admin.invite({'emails': [MIA]})[0], 200)
        self.mia = self.browser()
        self.web_login(self.mia, MIA)

    def test_changes_come_from_this_page_only(self):
        ask = {'to': 'alex-chen-example-com', 'text': '周四上线吗？'}
        self.assertEqual(self.mia.post('ask', ask, origin=None)[0], 403)
        self.assertEqual(self.mia.post('ask', ask, origin='https://evil.example')[0], 403)
        self.assertEqual(self.mia.post('ask', ask, kind='text/plain')[0], 403)
        self.assertEqual(self.mia.post('ask', ask)[0], 200)

    def test_what_only_a_mac_does_is_not_done_here(self):
        for what in ('tool-install', 'tools-check', 'reads', 'local-dirs', 'quick-key', 'claim', 'notion', 'site-add', 'confirm-first'):
            self.assertEqual(self.mia.post(what, {})[0], 404, what)
        self.assertEqual(self.mia.get('badge')[0], 404)

    def test_without_the_cookie_nobody_is_logged_in(self):
        stranger = self.browser()
        self.assertEqual(stranger.get('state')[1]['stage'], 'login')
        self.assertEqual(stranger.post('ask', {'to': 'alex-chen-example-com', 'text': 'x'})[0], 409)

    def test_a_cookie_that_is_not_a_login_is_none(self):
        b = self.browser()
        b.jar['ct3'] = 'made-up'
        self.assertEqual(b.get('state')[1]['stage'], 'login')
        self.assertNotIn('ct3', b.jar)

    def test_logging_out_ends_the_login_here_and_at_the_relay(self):
        token = self.mia.jar['ct3']
        self.assertEqual(self.mia.post('logout')[0], 200)
        self.assertNotIn('ct3', self.mia.jar)
        self.assertFalse([k for k in self.web.apps if k.startswith('u')])
        with self.assertRaises(relay_server.Refuse):
            self.relay.who(token)

    def test_a_core_put_away_comes_back_from_the_cookie(self):
        for key in [k for k in self.web.apps]:          # put away (nobody used it), or the relay started again
            self.web._drop(key)
        state = self.mia.get('state')[1]
        self.assertEqual((state['stage'], state['me']), ('in', 'Mia Lin'))

    def test_a_new_name_is_said_without_saying_a_computer(self):
        self.assertEqual(self.mia.post('name', {'name': 'Mia Lin'})[0], 200)
        row = self.relay.row('select name, device from members where email=?', MIA)
        self.assertEqual((row['name'], row['device']), ('Mia Lin', ''))
        self.core(MIA).tick(time.time())
        self.assertEqual(self.mia.get('state')[1]['me'], 'Mia Lin')


class Connect(Case):
    """The small agent program on a Mac: installed with the command the page gives, logged in with its one-time code."""

    def setUp(self):
        super().setUp()
        self.alex = self.person(ALEX)
        self.assertEqual(self.alex.invite({'emails': [MIA]})[0], 200)
        self.mia = self.browser()
        self.web_login(self.mia, MIA)

    def agent_code(self):
        status, out = self.mia.post('agent-code')
        self.assertEqual(status, 200, out)
        return out['command'].split()[-1], out

    def test_the_page_gives_a_command_that_installs_it(self):
        code, out = self.agent_code()
        self.assertEqual(out['command'], 'curl -fsSL http://127.0.0.1:%d/agent/install.sh | sh -s -- %s' % (self.port, code))
        status, script, headers = self.browser().ask('GET', '/agent/install.sh')
        self.assertEqual(status, 200)
        self.assertIn("WEB='http://127.0.0.1:%d'" % self.port, script)
        self.assertIn('--connect "$CODE"', script)
        self.assertIn('com.coteam3.agent', script)
        self.web.api_url = 'https://relay.example.com'          # programs talk to the relay's own address, where it has one
        self.assertIn("RELAY='https://relay.example.com'", self.browser().ask('GET', '/agent/install.sh')[1])
        odd = self.browser()
        odd.host = "x'; touch /tmp/no; '"                       # what a request says it was sent to is not put into the script
        self.assertEqual(odd.ask('GET', '/agent/install.sh')[0], 400)
        self.web.url = 'https://app.example.com'                # where the address is set, it is that one, whatever the request says
        status, script, _ = odd.ask('GET', '/agent/install.sh')
        self.assertEqual(status, 200)
        self.assertIn("WEB='https://app.example.com'", script)
        self.assertNotIn('touch', script)

    def test_the_bundle_is_handed_out_when_it_is_there(self):
        self.assertEqual(self.browser().ask('GET', '/agent/' + web.AGENT)[0], 404)
        os.makedirs(self.web.dist, exist_ok=True)
        with open(os.path.join(self.web.dist, web.AGENT), 'wb') as f:
            f.write(b'\x1f\x8b bundle')
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        c.request('GET', '/agent/' + web.AGENT)
        r = c.getresponse()
        self.assertEqual((r.status, r.read()), (200, b'\x1f\x8b bundle'))
        c.close()

    def test_the_code_logs_a_computer_in_once_and_it_drafts_for_her(self):
        code, _ = self.agent_code()
        mac = self.computer(MIA)
        status, out = mac.connect(self.url, code)
        self.assertEqual(status, 200, out)
        self.assertEqual((mac.cfg['email'], mac.state()['stage']), (MIA, 'in'))
        self.assertTrue(self.device(MIA))                      # she has a computer that drafts for her now
        self.assertEqual(self.computer(MIA, at='2').connect(self.url, code)[0], 400)      # once

    def test_a_code_that_is_old_or_made_up_logs_nobody_in(self):
        code, _ = self.agent_code()
        self.relay.rows('update connect_codes set made=made-?', relay_server.CONNECT_LIFE + 1)
        status, out = self.computer(MIA).connect(self.url, code)
        self.assertEqual(status, 400)
        self.assertIn('连接码不对或已经过期', out['error'])
        self.assertEqual(self.computer(MIA, at='2').connect(self.url, 'made-up')[0], 400)

    def test_the_newest_mac_app_is_downloaded_from_one_address(self):
        self.assertEqual(self.browser().ask('GET', '/download/mac')[0], 404)
        os.makedirs(self.web.dist, exist_ok=True)
        for name, body in (('Co-Team-3-0.0.1-arm64.dmg', b'one'), ('Co-Team-3-0.0.10-arm64.dmg', b'ten'), ('Co-Team-3-0.0.2-arm64.dmg', b'two')):
            with open(os.path.join(self.web.dist, name), 'wb') as f:
                f.write(body)
        status, _, headers = self.browser().ask('GET', '/download/mac')
        self.assertEqual((status, headers['Location']), (302, '/download/Co-Team-3-0.0.10-arm64.dmg'))      # by number, not by letters
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        c.request('GET', '/download/Co-Team-3-0.0.10-arm64.dmg')
        r = c.getresponse()
        self.assertEqual((r.status, r.read(), r.headers['Content-Length']), (200, b'ten', '3'))
        c.close()
        self.assertEqual(self.browser().ask('GET', '/download/..%2Frelay.db')[0], 404)        # nothing else of the folder
        for path, status in (('/download/mac', 302), ('/download/Co-Team-3-0.0.10-arm64.dmg', 200)):      # asked what it is first
            c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
            c.request('HEAD', path)
            r = c.getresponse()
            self.assertEqual((r.status, r.read()), (status, b''), path)
            if status == 200:
                self.assertEqual(r.headers['Content-Length'], '3')
            c.close()

    def test_installed_programs_are_told_what_is_newest(self):
        status, said, _ = self.browser().ask('GET', '/agent/latest.json')
        self.assertEqual((status, said), (200, {'agent': None, 'app': None}))
        os.makedirs(self.web.dist, exist_ok=True)
        with open(os.path.join(self.web.dist, 'agent.json'), 'w') as f:
            json.dump({'build': 2026121701, 'version': '0.0.2', 'file': web.AGENT, 'size': 3, 'sha256': 'x'}, f)
        for name in ('Co-Team-3-0.0.1-arm64.dmg', 'Co-Team-3-0.0.2-arm64.dmg'):
            open(os.path.join(self.web.dist, name), 'wb').close()
        said = self.browser().ask('GET', '/agent/latest.json')[1]
        self.assertEqual((said['agent']['build'], said['app']), (2026121701, {'version': '0.0.2', 'path': '/download/mac'}))

    def test_the_page_is_told_the_newest_mac_app(self):
        mac = self.alex                                  # his Mac, in the team
        self.assertIsNone(mac.state()['latest_app'])
        mac.latest = {'app': {'version': '0.0.2', 'path': '/download/mac'}, 'url': 'https://relay.example'}
        self.assertEqual(mac.state()['latest_app'], {'version': '0.0.2', 'path': '/download/mac', 'url': 'https://relay.example/download/mac'})

    def test_without_a_login_there_is_no_code(self):
        self.assertEqual(self.browser().post('agent-code')[0], 409)


class OnlyTheBrowser(Case):
    """Mia has no Mac: she asks in the browser, and answers there herself."""

    def setUp(self):
        super().setUp()
        self.alex = self.person(ALEX)
        self.assertEqual(self.alex.invite({'emails': [MIA]})[0], 200)
        self.mia = self.browser()
        self.web_login(self.mia, MIA)
        self.mia_core = self.core(MIA)

    def test_she_asks_and_his_agent_answers(self):
        cid = self.mia.post('ask', {'to': 'alex-chen-example-com', 'text': '周四上线吗？'})[1]['id']
        self.alex.tick(time.time())              # his agent drafts on his Mac
        view = self.alex.conv_view(cid)[1]
        self.assertEqual(view['draft']['text'], '草稿：回答了 1 个问题')
        self.assertEqual(self.alex.confirm({'id': cid, 'q': view['draft']['q'], 'text': '对，周四。'})[0], 200)
        self.alex.box.sync()
        self.mia_core.tick(time.time())
        seen = self.mia.get('conv?id=' + cid)[1]
        self.assertEqual([m['text'] for m in seen['messages']], ['周四上线吗？', '对，周四。'])

    def test_asked_she_answers_herself(self):
        self.alex.tick(time.time())
        self.mia_core.tick(time.time())          # her card: she is here, in a browser
        cid = self.alex.ask({'to': 'mia-lin-example-com', 'text': '设计稿哪天给？'})[1]['id']
        self.alex.box.sync()
        self.mia_core.tick(time.time())          # no assistant: an empty draft that says so
        state = self.mia.get('state')[1]
        line = [c for c in state['incoming'] if c['id'] == cid][0]
        self.assertTrue(line['manual'])
        draft = self.mia.get('conv?id=' + cid)[1]['draft']
        self.assertEqual((draft['text'], draft['note']), ('', web.ONLY_WEB))
        self.assertEqual(self.mia.post('confirm', {'id': cid, 'q': draft['q'], 'text': '周五给。'})[0], 200)
        self.mia_core.box.sync()
        self.alex.tick(time.time())
        self.assertEqual([m['text'] for m in self.alex.conv_view(cid)[1]['messages']], ['设计稿哪天给？', '周五给。'])
        self.assertEqual(self.prompts, [])       # nobody's assistant was asked anything for it

    def test_she_is_not_offered_to_ask_herself(self):
        self.mia_core.tick(time.time())
        names = [c['name'] for c in self.mia.get('state')[1]['colleagues']]
        self.assertEqual(names, ['Alex Chen'])           # asking oneself is trying one's own agent: she has none

    def test_his_mac_tells_she_answers_herself(self):
        self.mia_core.tick(time.time())
        self.alex.tick(time.time())
        line = [c for c in self.alex.state()['colleagues'] if c['slug'] == 'mia-lin-example-com'][0]
        self.assertEqual((line['app'], line['online']), (False, True))
        self.assertFalse(self.alex.thread_view('mia-lin-example-com')[1]['app'])
        self.assertTrue(self.alex.thread_view('alex-chen-example-com')[1]['app'])

    def test_the_invitation_says_where_the_page_is(self):
        self.web.url = 'https://app.coteam3.com'
        self.assertEqual(self.alex.invite({'emails': [SAM]})[0], 200)
        text = [m for m in self.mail.sent if m['to'] == SAM][-1]['text']
        self.assertIn('Open https://app.coteam3.com in your browser and sign in with this address: ' + SAM, text)
        self.assertIn('install the Mac app', text)

    def test_nothing_of_a_mac_shows_for_her(self):
        self.mia_core.tick(time.time())
        state = self.mia.get('state')[1]
        self.assertEqual((state['tool'], state['tools'], state['readers']), (None, [], []))
        self.assertEqual(self.device(MIA), '')


class BesideTheMac(Case):
    """Alex has his Mac, and opens the page in a browser too."""

    def setUp(self):
        super().setUp()
        self.alex, self.mia = self.person(ALEX), self.person(MIA)
        self.all(self.alex, self.mia, self.alex)
        self.machine = self.device(ALEX)
        self.b = self.browser()
        self.web_login(self.b, ALEX)
        self.alex_web = self.core(ALEX)

    def test_the_browser_never_stops_the_mac(self):
        self.alex_web.tick(time.time())
        self.alex.tick(time.time())
        self.assertEqual(self.device(ALEX), self.machine)
        self.assertEqual(self.alex.state()['stage'], 'in')
        self.assertEqual(self.b.get('state')[1]['mac'], True)

    def test_his_mac_drafts_and_the_browser_may_answer_instead(self):
        cid = self.mia.ask({'to': 'alex-chen-example-com', 'text': '周四上线吗？'})[1]['id']
        self.mia.box.sync()
        self.alex_web.tick(time.time())          # before his Mac: the browser writes nothing about it
        draft = self.b.get('conv?id=' + cid)[1]['draft']
        self.assertEqual((draft['text'], draft['note']), ('', web.ON_MAC))
        self.mia.tick(time.time())
        self.assertEqual(self.mia.conv_view(cid)[1]['state'], 'sent')
        self.alex.tick(time.time())              # his Mac drafts
        self.assertEqual(self.alex.conv_view(cid)[1]['draft']['text'], '草稿：回答了 1 个问题')
        self.assertEqual(self.b.post('confirm', {'id': cid, 'q': draft['q'], 'text': '对，周四。'})[0], 200)
        self.alex_web.box.sync()
        self.alex.tick(time.time())              # the Mac sees it answered: its draft is dropped
        self.assertIsNone(self.alex.conv_view(cid)[1]['draft'])
        self.mia.tick(time.time())
        self.assertEqual([m['text'] for m in self.mia.conv_view(cid)[1]['messages']], ['周四上线吗？', '对，周四。'])

    def mac_listens(self):
        """His Mac answers what his browser asks, as its own thread does in the app."""
        import threading
        stop = threading.Event()

        def run():
            while not stop.is_set():
                self.alex._browser_once(wait=1)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.addCleanup(lambda: (stop.set(), t.join(5)))
        deadline = time.time() + 5
        while (self.alex.cfg['team'], ALEX) not in self.relay.listening and time.time() < deadline:
            time.sleep(0.05)

    def asked_and_drafted(self):
        cid = self.mia.ask({'to': 'alex-chen-example-com', 'text': '周四上线吗？'})[1]['id']
        self.mia.box.sync()
        self.alex.tick(time.time())              # his Mac drafts
        self.alex_web.tick(time.time())
        return cid

    def test_the_browser_shows_the_draft_his_mac_wrote_and_confirms_it_there(self):
        self.mac_listens()
        cid = self.asked_and_drafted()
        zone = self.b.get('thread?with=mia-lin-example-com')[1]['zones'][0]
        self.assertEqual(zone['draft']['text'], '草稿：回答了 1 个问题')
        self.assertEqual(zone['draft']['unsure'], ['11-17 只有一处依据'])
        self.assertEqual(self.b.post('draft', {'id': cid, 'q': zone['q'], 'text': '对，周四。'})[0], 200)
        self.assertEqual(self.alex.conv_view(cid)[1]['draft']['text'], '对，周四。')        # edited on the Mac
        self.assertEqual(self.b.post('confirm', {'id': cid, 'q': zone['q'], 'text': '对，周四。', 'covers': [zone['q']]})[0], 200)
        self.assertIsNone(self.alex.conv_view(cid)[1]['draft'])                        # confirmed by the Mac
        self.alex.box.sync()
        self.mia.tick(time.time())
        self.assertEqual([m['text'] for m in self.mia.conv_view(cid)[1]['messages']], ['周四上线吗？', '对，周四。'])
        team = self.alex.cfg['team']                  # the draft went through the relay, and was not kept there
        kept = json.dumps([self.relay._opened(team, f) for f in self.relay.rows('select * from files where team=? and gone=0', team)],
                          ensure_ascii=False)
        self.assertNotIn('草稿：回答了', kept)
        self.assertNotIn('11-17 只有一处依据', kept)
        self.assertEqual((self.relay.calls.get((team, ALEX)) or [], self.relay.replies), ([], {}))      # nothing waits in memory either

    def test_the_browser_is_a_window_of_his_mac(self):
        self.mac_listens()
        self.asked_and_drafted()
        state = self.b.get('state')[1]
        line = [c for c in state['colleagues'] if c['slug'] == 'mia-lin-example-com'][0]
        self.assertEqual((state['mac_on'], state['web'], line['need'], line['unsure']), (True, True, 1, 1))
        self.assertEqual(state['tool'], self.alex.state()['tool'])            # what only his Mac knows, shown here too

    def test_what_one_window_changes_the_other_shows(self):
        self.mac_listens()
        self.alex._allowed_here = lambda text: True                                  # he allows it on his Mac
        self.assertEqual(self.b.post('confirm-first', {'on': False})[1].get('said'), app_module.lang.t(app_module.ASKED_CHANGE))
        deadline = time.time() + 5
        while self.alex.state()['confirm'] and time.time() < deadline:
            time.sleep(0.1)
        self.assertFalse(self.alex.state()['confirm'])                               # ...is so on his Mac, once allowed there
        self.alex.set_confirm_first({'on': True})                                    # changed on his Mac...
        self.assertTrue(self.b.get('state')[1]['confirm'])                           # ...is so in the browser
        self.assertEqual(self.b.post('about', {'with': 'mia-lin-example-com', 'text': '新人，回答要细'})[0], 200)
        self.assertEqual(self.alex.thread_view('mia-lin-example-com')[1]['about'], '新人，回答要细')

    def test_with_his_mac_off_he_answers_by_hand(self):
        cid = self.asked_and_drafted()           # nobody listens for the browser: not waited for
        began = time.time()
        zone = self.b.get('thread?with=mia-lin-example-com')[1]['zones'][0]
        self.assertLess(time.time() - began, 2)
        self.assertEqual((zone['draft']['text'], zone['draft']['note'], zone.get('mac')), ('', web.ON_MAC, None))
        self.assertEqual(self.b.post('revise', {'id': cid, 'q': zone['q'], 'ask': '短一点'}), (409, {'error': web.MAC_OFF}))
        self.assertEqual(self.b.post('reads', {'name': 'notion', 'on': True}), (409, {'error': web.MAC_NEEDED}))
        self.assertFalse(self.b.get('state')[1].get('mac_on'))
        self.assertEqual(self.b.post('confirm', {'id': cid, 'q': zone['q'], 'text': '对，周四。'})[0], 200)
        self.alex_web.box.sync()
        self.alex.tick(time.time())
        self.assertIsNone(self.alex.conv_view(cid)[1]['draft'])

    def test_the_log_keeps_what_was_done_not_the_waiting_and_looking(self):
        lines = []
        self.relay.access_log = lines.append
        self.mac_listens()                       # his Mac waits for what his browser wants, and answers it
        self.b.get('state')                      # the page reads its state, as it does every few seconds
        deadline = time.time() + 5
        while not self.b.get('state')[1].get('mac_on') and time.time() < deadline:
            time.sleep(0.2)                      # the Mac was asked, and answered
        self.b.get('thread?with=mia-lin-example-com')
        self.b.post('seen', {'with': 'mia-lin-example-com'})
        time.sleep(0.1)
        text = '\n'.join(lines)
        self.assertNotIn('/calls', text)
        self.assertNotIn('GET /api', text)
        self.assertIn('POST /api/:x 200', text)

    def test_his_mac_does_for_a_browser_what_its_page_does_but_not_its_own_business(self):
        for what in ('logout', 'login-start', 'create-team', 'claim', 'quick-key', 'notion-start', 'google-start'):
            self.assertEqual(self.alex._for_browser({'method': 'POST', 'what': what})[0], 403, what)
        self.assertEqual(self.alex._for_browser({'method': 'GET', 'what': 'badge'})[0], 403)
        self.assertEqual(self.alex._for_browser({'method': 'POST', 'what': 'confirm-first', 'body': {'on': False}})[1].get('asked_here'), True)
        self.assertEqual(self.alex._for_browser({'method': 'GET', 'what': 'state'})[0], 200)

    def test_a_drafting_tool_is_installed_from_a_browser_only_once_its_owner_allows_it_on_the_mac(self):
        asked, installed = [], []
        self.alex._allowed_here = lambda text: asked.append(text) or False
        self.alex.install_tool = lambda b: installed.append(b) or (200, {'ok': True})
        self.alex.aside = lambda fn: fn()
        status, out = self.alex._for_browser({'method': 'POST', 'what': 'tool-install', 'body': {'tool': 'codex'}})
        self.assertEqual((status, out.get('said')), (200, app_module.ASKED_HERE))
        self.assertIn('Codex', asked[0])
        self.assertEqual(installed, [])                 # not allowed on the Mac: nothing installed
        self.alex._allowed_here = lambda text: True
        self.alex._for_browser({'method': 'POST', 'what': 'tool-install', 'body': {'tool': 'codex'}})
        self.assertEqual(installed, [{'tool': 'codex'}])

    def browser_asks(self, what, body, allow):
        """What his browser asks his Mac, with his answer on the Mac. -> (what the browser is answered, what he was asked)"""
        asked = []
        self.alex._allowed_here = lambda text: asked.append(text) or allow
        self.alex.aside = lambda fn: fn()
        return self.alex._for_browser({'method': 'POST', 'what': what, 'body': body}), asked

    def test_what_lets_his_agent_read_more_or_answer_without_him_waits_for_him_on_the_mac(self):
        folder = os.path.join(self.tmp.name, 'notes')
        os.makedirs(folder)
        self.alex.set_local_dirs({'dirs': [self.tmp.name]})
        self.alex.set_reads({'name': 'localdocs', 'on': False})
        self.alex.set_unsaid({'text': '工资\n密码'})
        wider = [('reads', {'name': 'localdocs', 'on': True}, lambda: self.alex._reader().on('localdocs'), '本机文件夹'),
                 ('local-dirs', {'dirs': [folder]}, lambda: folder in str(self.alex.cfg.get('local_dirs')), 'notes'),
                 ('confirm-first', {'on': False}, lambda: not self.alex.confirm_first(), '回答发出前由我确认'),
                 ('unsaid', {'text': '工资'}, lambda: '密码' not in self.alex.unsaid(), '密码')]
        for what, body, done, said in wider:
            (status, out), asked = self.browser_asks(what, body, False)
            self.assertEqual((status, out.get('asked_here'), out.get('ok')), (200, True, None), what)
            self.assertIn(said, asked[0], what)
            self.assertFalse(done(), what)                    # not allowed on the Mac: as it was
            (status, out), asked = self.browser_asks(what, body, True)
            self.assertTrue(done(), what)                     # allowed: done
        for what, method in (('notion', 'set_notion'), ('site-add', 'site_add'), ('tool', 'set_tool'), ('team-share', 'team_share')):
            ran = []
            setattr(self.alex, method, lambda b, ran=ran: ran.append(b) or (200, {'ok': True}))
            body = {'token': 'ntn_x', 'name': 'Wiki', 'url': 'https://wiki.example.com', 'tool': 'codex', 'what': 'notion'}
            self.assertEqual(self.browser_asks(what, body, False)[0][1].get('asked_here'), True, what)
            self.assertEqual(ran, [], what)
            self.browser_asks(what, body, True)
            self.assertEqual(len(ran), 1, what)

    def test_what_narrows_it_is_done_at_once(self):
        self.alex.set_unsaid({'text': '工资'})
        for what, body in (('reads', {'name': 'gmail', 'on': False}), ('confirm-first', {'on': True}), ('unsaid', {'text': '工资\n密码'}),
                           ('local-dirs', {'dirs': []}), ('notion', {'token': ''})):
            (status, out), asked = self.browser_asks(what, body, False)
            self.assertEqual((status, asked), (200, []), what)
            self.assertNotIn('asked_here', out, what)
        self.assertFalse(self.alex._reader().on('gmail'))
        self.assertIn('密码', self.alex.unsaid())

    def test_letting_the_team_read_a_kind_again_is_asked_and_banning_one_is_not(self):
        sent = []
        self.alex.set_rules = lambda b: sent.append(b) or (200, {'ok': True})
        self.alex._save('rules.json', {'banned_kinds': ['gmail']})
        (status, out), asked = self.browser_asks('rules', {'banned_kinds': []}, False)
        self.assertEqual((out.get('asked_here'), sent), (True, []))
        self.assertIn('Gmail', asked[0])
        (status, out), asked = self.browser_asks('rules', {'banned_kinds': ['gmail', 'notion']}, False)
        self.assertEqual((asked, len(sent)), ([], 1))

    def test_what_cannot_be_read_now_is_said_at_once_not_asked_on_the_mac(self):
        (status, out), asked = self.browser_asks('reads', {'name': 'gmail', 'on': True}, True)
        self.assertEqual((status, asked), (409, []))

    def test_the_first_folders_and_their_switch_are_asked_once(self):
        folder = os.path.join(self.tmp.name, 'first')
        os.makedirs(folder)
        self.alex.set_reads({'name': 'localdocs', 'on': False})
        (status, out), asked = self.browser_asks('local-dirs', {'dirs': [folder], 'open': True}, True)
        self.assertEqual(len(asked), 1)
        self.assertTrue(self.alex._reader().on('localdocs'))
        (status, out), asked = self.browser_asks('local-dirs', {'dirs': ['/no/such/folder']}, True)
        self.assertEqual((status, asked), (400, []))          # refused at once, not after a click on the Mac

    def test_what_did_not_get_through_after_he_allowed_it_is_said_on_the_mac(self):
        told = []
        self.alex._tell_here = told.append
        self.alex.site_add = lambda b: (400, {'error': '令牌不对'})
        self.browser_asks('site-add', {'name': 'Wiki', 'url': 'https://wiki.example.com'}, True)
        self.assertIn('令牌不对', told[0])

    def test_a_link_is_opened_by_the_browser_not_on_the_mac(self):
        opened = []
        self.alex.open_link = lambda b: opened.append(b) or (200, {'ok': True})
        self.assertEqual(self.alex._for_browser({'method': 'POST', 'what': 'open-link', 'body': {'url': 'https://example.com'}})[0], 403)
        self.assertEqual(opened, [])
        pages = []
        self.alex.open_page = lambda b: pages.append(b) or (200, {'ok': True, 'url': 'https://example.com'})
        self.alex._for_browser({'method': 'POST', 'what': 'open-page', 'body': {'kind': 'notion'}})
        self.assertTrue(pages[0]['address_only'])             # only where it is, for the browser to open

    def test_logging_out_in_the_browser_leaves_his_mac_logged_in(self):
        self.mac_listens()
        self.assertEqual(self.b.post('logout')[0], 200)
        self.assertEqual(self.alex.state()['stage'], 'in')

    def test_nobody_else_asks_his_mac(self):
        self.mac_listens()
        team = self.alex.cfg['team']
        self.assertIsNone(self.relay.mac_ask(team, MIA, 'GET', 'state', wait=1))      # her own: she has no Mac listening
        b = self.browser()
        status, _, _ = b.ask('POST', '/v1/teams/%s/calls' % team, {'method': 'GET', 'what': 'state'})
        self.assertEqual(status, 404)                # no route puts a request there

    def test_the_browser_leaves_his_card_to_the_mac(self):
        self.alex.tick(time.time())
        card = self.relay.row("select author from files where path like 'presence/alex%'")
        before = self.relay.row("select seq from files where path like 'presence/alex%'")['seq']
        self.alex_web._beat(time.time(), force=True)
        self.assertEqual(self.relay.row("select seq from files where path like 'presence/alex%'")['seq'], before)
        self.assertTrue(card)


if __name__ == '__main__':
    unittest.main()


class Counted(Case):
    """How the page in a browser is used is written down at the relay: that it was opened, whether its Mac was on,
    and what only the Mac does that was not done. Never what was said."""

    def events(self, name):
        return [(r['user'], r['client'], json.loads(r['props'])) for r in self.relay.rows('select user, client, props from events where name=? order by n', name)]

    def test_a_page_opened_is_counted_once_a_visit(self):
        self.alex = self.person(ALEX)
        self.assertEqual(self.alex.invite({'emails': [MIA]})[0], 200)
        mia = self.browser()
        self.web_login(mia, MIA)
        uid = self.relay.row('select id from accounts where email=?', MIA)['id']
        for _ in range(3):
            self.assertEqual(mia.get('state')[0], 200)
        self.assertEqual(self.events('web_open'), [(uid, 'web', {'mac': 'none'})])          # she has no Mac
        self.assertIn((MIA, 'web'), [(r['email'], r['kind']) for r in self.relay.rows('select email, kind from active_ends')])
        self.core(MIA).looked -= web.VISIT + 1                                              # half an hour later, again
        mia.get('state')
        self.assertEqual(len(self.events('web_open')), 2)

    def test_what_his_mac_did_not_do_is_counted_with_why(self):
        self.alex, self.mia = self.person(ALEX), self.person(MIA)
        self.all(self.alex, self.mia, self.alex)
        b = self.browser()
        self.web_login(b, ALEX)
        uid = self.relay.row('select id from accounts where email=?', ALEX)['id']
        b.get('state')
        self.assertEqual(self.events('web_open'), [(uid, 'web', {'mac': 'off'})])          # his Mac is set up, and not on
        self.assertEqual(b.post('revise', {'id': 'x', 'q': 'y', 'ask': '短一点'})[0], 409)
        self.assertEqual(b.post('tools-check', {})[0], 409)
        self.assertEqual(self.events('web_mac_fail'), [(uid, 'web', {'what': 'revise', 'why': 'off'}), (uid, 'web', {'what': 'other', 'why': 'off'})])
        core = self.core(ALEX)
        from unittest import mock
        with mock.patch.object(core, 'mac_on', return_value=True), mock.patch.object(core, '_mac', return_value=None):
            self.assertEqual(b.post('revise', {'id': 'x', 'q': 'y', 'ask': '短一点'})[0], 409)        # on, and it did not answer
        self.assertEqual(self.events('web_mac_fail')[-1], (uid, 'web', {'what': 'revise', 'why': 'timeout'}))
        self.assertEqual(len(self.events('web_mac_fail')), 3)                               # counted once, not as "off" too
        with open(os.path.join(self.tmp.name, 'relay.db'), 'rb') as f:
            self.assertNotIn('短一点'.encode('utf-8'), f.read())

    def test_what_is_done_in_the_browser_is_written_down_here_and_she_may_switch_it_off(self):
        self.alex = self.person(ALEX)
        self.assertEqual(self.alex.invite({'emails': [MIA]})[0], 200)
        mia = self.browser()
        self.web_login(mia, MIA)
        self.assertEqual(mia.post('ask', {'to': 'alex-chen-example-com', 'text': '周四上线吗？'})[0], 200)
        uid = self.relay.row('select id from accounts where email=?', MIA)['id']
        self.assertEqual(self.events('ask'), [(uid, 'web', {'to': 'colleague', 'more': False, 'quote': False, 'via': 'web'})])
        self.assertTrue(mia.get('state')[1]['usage'])
        self.assertEqual(mia.post('usage', {'on': False})[0], 200)                  # in the browser too, without a Mac
        self.assertFalse(mia.get('state')[1]['usage'])
        mia.post('ask', {'to': 'alex-chen-example-com', 'text': '那周五呢？'})
        self.assertEqual(len(self.events('ask')), 1)

    def test_downloads_and_install_commands_are_counted_by_the_day(self):
        counted = lambda what: self.relay.row("select sum(n) n from usage where team='' and what=?", what)['n'] or 0
        os.makedirs(self.web.dist, exist_ok=True)
        with open(os.path.join(self.web.dist, 'Co-Team-3-0.0.1-arm64.dmg'), 'wb') as f:
            f.write(b'one')
        for method in ('GET', 'HEAD', 'GET'):
            c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
            c.request(method, '/download/Co-Team-3-0.0.1-arm64.dmg')
            c.getresponse().read()
            c.close()
        self.assertEqual(self.browser().ask('GET', '/download/mac')[0], 302)      # the address everyone is given: the file is what counts
        self.assertEqual(self.browser().ask('GET', '/download/Co-Team-3-0.0.9-arm64.dmg')[0], 404)
        self.assertEqual(counted('dl_mac'), 2)                                     # what was asked about (HEAD) or is not there: not
        self.assertEqual(self.browser().ask('GET', '/agent/install.sh')[0], 200)
        self.assertEqual(counted('dl_agent'), 1)
        self.assertEqual(self.relay._reach(7)['dl_mac'], 2)


class NewPages(Case):
    """A page opened without a cookie gets a core of its own on the server: one place makes so many an hour."""

    def test_so_many_new_pages_from_one_place_in_an_hour(self):
        from unittest import mock
        with mock.patch.object(web, 'PRE_LIMIT', (2, 3600)):
            self.assertEqual([self.browser().get('state')[0] for _ in range(3)], [200, 200, 429])
            again = self.browser()
            self.assertEqual(again.get('state')[0], 429)
        b = self.browser()
        self.relay.often = relay_server.Limiter()
        self.assertEqual(b.get('state')[0], 200)
        self.assertEqual(b.get('state')[0], 200)                    # its own core again: not a new one

    def test_the_folders_of_cores_put_away_go_with_the_sweep(self):
        b = self.browser()
        b.get('state')
        key = [k for k in self.web.apps if k.startswith('p')][0]
        folder = self.web.apps[key].dir
        with self.web.lock:
            self.web._drop(key)
            self.web._delete_gone(time.time())
        self.assertTrue(os.path.isdir(folder))                      # its last look at the relay may still be on its way
        with self.web.lock:
            self.web._delete_gone(time.time() + 31)
        self.assertFalse(os.path.isdir(folder))
