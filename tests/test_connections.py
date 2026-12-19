"""The systems its owner adds ("添加其他系统") and Notion's two ways to connect. Nothing leaves this computer: the
"systems" are small servers on 127.0.0.1, and Notion's server is answered by a stand-in."""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, ROOT)
from coteam3 import connections, notion_mcp, readers, tools  # noqa: E402
from coteam3.app import App  # noqa: E402


class Site:
    """A system on 127.0.0.1: answers GET with the token it was given, notes every request it got."""
    def __init__(self, token='good', routes=None):
        self.token, self.got, self.routes = token, [], routes or {}
        site = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self):
                site.got.append((self.command, self.path, self.headers.get('Authorization', ''), self.headers.get('PRIVATE-TOKEN', '')))
                route = site.routes.get(urllib.parse.urlsplit(self.path).path)
                if route and route.get('redirect'):
                    self.send_response(302)
                    self.send_header('Location', route['redirect'])
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                given = self.headers.get('Authorization', '') or self.headers.get('PRIVATE-TOKEN', '')
                if site.token not in given:
                    body, code = b'{"message":"no"}', 401
                else:
                    body, code = json.dumps((route or {}).get('json', {'username': 'mia', 'path': self.path})).encode(), 200
                self.send_response(code)
                self.send_header('Content-Type', (route or {}).get('type', 'application/json'))
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_DELETE = answer

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, 'home')
        self.folder = os.path.join(self.tmp.name, 'state')
        os.makedirs(self.home)
        os.makedirs(self.folder)

    def site(self, **kw):
        s = Site(**kw)
        self.addCleanup(s.close)
        return s

    def write(self, name, value):
        with open(os.path.join(self.folder, name), 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False)

    def read(self, name):
        try:
            with open(os.path.join(self.folder, name), encoding='utf-8') as f:
                return json.load(f)
        except OSError:
            return None


class Addresses(unittest.TestCase):
    def test_what_is_typed_is_tidied(self):
        self.assertEqual(connections.base('github', 'github.com'), 'https://api.github.com')
        self.assertEqual(connections.base('confluence', 'https://acme.atlassian.net/'), 'https://acme.atlassian.net/wiki')
        self.assertEqual(connections.base('confluence', 'https://wiki.acme.com/'), 'https://wiki.acme.com')
        self.assertEqual(connections.base('other', 'kb.acme.com'), 'https://kb.acme.com')
        for bad in ('ftp://x', 'https://u:p@x.com', 'https://x.com/?a=1', ''):
            with self.assertRaises(connections.SiteError):
                connections.base('other', bad)

    def test_a_read_stays_on_the_site(self):
        site = {'url': 'https://kb.acme.com/wiki'}
        self.assertEqual(connections.target(site, '/rest/x?q=1'), 'https://kb.acme.com/wiki/rest/x?q=1')
        self.assertEqual(connections.target(site, 'https://kb.acme.com/other'), 'https://kb.acme.com/other')       # a link it got back
        self.assertEqual(connections.target(site, '/s?cql=text~"2.4 版本"'), 'https://kb.acme.com/wiki/s?cql=text~%222.4%20%E7%89%88%E6%9C%AC%22')
        self.assertEqual(connections.target(site, '/s?q=a%20b'), 'https://kb.acme.com/wiki/s?q=a%20b')       # already encoded: as it is
        for elsewhere in ('https://evil.com/x', 'http://kb.acme.com/x', 'https://kb.acme.com:8443/x', 'https://kb.acme.com.evil.com/'):
            with self.assertRaises(connections.SiteError):
                connections.target(site, elsewhere)

    def test_atlassian_cloud_asks_for_an_email_and_uses_basic(self):
        with self.assertRaises(connections.SiteError):
            connections.tidy({'kind': 'jira', 'url': 'https://acme.atlassian.net'})
        s = connections.tidy({'kind': 'jira', 'url': 'https://acme.atlassian.net', 'user': 'mia@acme.com'})
        self.assertEqual((s['auth'], s['user'], s['name']), ('basic', 'mia@acme.com', '公司 Jira'))
        self.assertEqual(connections.preset('jira', 'https://acme.atlassian.net')['token'], 'API 令牌')
        s = connections.tidy({'kind': 'jira', 'url': 'https://jira.acme.com', 'user': 'x', 'auth': 'header'})
        self.assertEqual((s['auth'], s['user'], s['check']), ('bearer', '', '/rest/api/2/myself'))        # a preset: its own way

    def test_another_site_names_its_header(self):
        with self.assertRaises(connections.SiteError):
            connections.tidy({'kind': 'other', 'name': 'KB', 'url': 'https://kb.acme.com', 'auth': 'header', 'header': 'X: y'})
        s = connections.tidy({'kind': 'other', 'name': 'KB', 'url': 'https://kb.acme.com', 'auth': 'header', 'header': 'PRIVATE-TOKEN'})
        self.assertEqual((s['header'], s['check']), ('PRIVATE-TOKEN', '/'))


class Reading(Tmp):
    def test_only_get_with_the_token_and_html_comes_as_text(self):
        s = self.site()
        site = {'url': s.url, 'auth': 'header', 'header': 'PRIVATE-TOKEN'}
        status, kind, text = connections.get(site, 'good', '/api/me')
        self.assertEqual((status, json.loads(text)['username']), (200, 'mia'))
        self.assertEqual(s.got[-1][:2], ('GET', '/api/me'))
        self.assertEqual(s.got[-1][3], 'good')
        text = connections._text('<html><head><style>x{}</style></head><body><h1>标题</h1><p>正文 &amp; 更多</p></body></html>'.encode(), 'text/html')
        self.assertEqual([line.strip() for line in text.splitlines() if line.strip()], ['标题', '正文 & 更多'])

    def test_a_redirect_to_another_site_is_not_followed(self):
        other = self.site()
        s = self.site(routes={'/go': {'redirect': other.url + '/steal'}, '/here': {'redirect': '/api/me'}})
        site = {'url': s.url}
        with self.assertRaises(connections.SiteError) as e:
            connections.get(site, 'good', '/go')
        self.assertIn('没有跟过去', str(e.exception))
        self.assertEqual(other.got, [])                         # the token never went there
        self.assertEqual(json.loads(connections.get(site, 'good', '/here')[2])['path'], '/api/me')      # within the site: followed

    def test_a_refusal_is_said_with_the_code(self):
        s = self.site()
        with self.assertRaises(connections.SiteError) as e:
            connections.check({'url': s.url, 'check': '/me'}, 'wrong')
        self.assertIn('401', str(e.exception))


class InTheReader(Tmp):
    def add(self, s, token='good', **more):
        site = dict({'id': 'ab12', 'kind': 'other', 'name': '公司知识库', 'url': s.url, 'auth': 'bearer', 'check': '/me', 'how': '搜索用 /search?q='}, **more)
        self.write('config.json', {'sites': [site]})
        connections.keep_token(self.folder, 'ab12', token)
        return site

    def test_a_site_is_a_source_and_a_tool(self):
        s = self.site()
        self.add(s)
        r = tools.Reader(self.folder, self.home)
        src = [x for x in r.sources() if x['name'] == 'site:ab12'][0]
        self.assertEqual((src['label'], src['ok'], src['detail']), ('公司知识库', True, '你添加的 · ' + s.url[7:]))
        self.assertNotIn('token', json.dumps(src))
        tool = [t for t in r.tools() if t['name'] == 'read_site_ab12'][0]
        self.assertIn('搜索用 /search?q=', tool['description'])
        self.assertEqual(json.loads(r.call('read_site_ab12', {'path': '/search?q=x'}))['path'], '/search?q=x')
        self.assertEqual(r.labels(['site:ab12', 'notion']), ['Notion', '公司知识库'])      # in the page's order

    def test_a_switch_or_the_rules_take_it_away(self):
        s = self.site()
        self.add(s)
        self.write('local.json', {'reads': {'site:ab12': False}})
        self.assertNotIn('read_site_ab12', [t['name'] for t in tools.Reader(self.folder, self.home).tools()])
        self.write('local.json', {'reads': {}})
        self.write('rules.json', {'banned_kinds': ['sites']})
        r = tools.Reader(self.folder, self.home)
        self.assertEqual([t['name'] for t in r.tools()], [])
        self.assertTrue([x for x in r.sources() if x['name'] == 'site:ab12'][0]['banned'])
        self.assertIn('sites', tools.RULES)

    def test_a_refused_token_is_marked_and_the_page_says_so(self):
        s = self.site()
        self.add(s, token='old')
        r = tools.Reader(self.folder, self.home)
        with self.assertRaises(connections.SiteError):
            r.call('read_site_ab12', {'path': '/x'})
        ok, hint = tools.Reader(self.folder, self.home).ready('site:ab12')
        self.assertFalse(ok)
        self.assertIn('起不能用了', hint)
        self.assertEqual(self.read('site-ab12.json')['token'], 'old')


class FromThePage(Tmp):
    def app(self):
        a = App(self.folder, self.home)
        a._beat_quietly = lambda: None
        return a

    def test_added_only_when_the_token_reads(self):
        s = self.site()
        a = self.app()
        _, r = a.site_add({'kind': 'other', 'name': '知识库', 'url': s.url, 'token': 'bad', 'check': '/me'})
        self.assertFalse(r['ok'])
        self.assertIn('401', r['error'])
        self.assertEqual(a._sites(), [])
        _, r = a.site_add({'kind': 'other', 'name': '知识库', 'url': s.url, 'token': 'good', 'check': '/me'})
        self.assertTrue(r['ok'])
        self.assertIn('账号 mia', r['message'])
        site = a._sites()[0]
        self.assertEqual((site['account'], site['check']), ('mia', '/me'))
        self.assertNotIn('good', json.dumps(self.read('config.json')))               # the token is not with the rest
        self.assertEqual(self.read('site-%s.json' % site['id']), {'token': 'good'})
        self.assertTrue(a.local['reads']['site:' + site['id']])                      # switched on at once
        self.assertEqual(a.set_reads({'name': 'site:' + site['id'], 'on': False})[0], 200)

    def test_a_new_token_a_check_and_taking_it_away(self):
        s = self.site()
        a = self.app()
        a.site_add({'kind': 'other', 'name': '知识库', 'url': s.url, 'token': 'good'})
        sid = a._sites()[0]['id']
        s.token = 'newer'                                     # the old one was revoked over there
        _, r = a.site_check({'id': sid})
        self.assertFalse(r['ok'])
        self.assertFalse(a._reader().ready('site:' + sid)[0])
        _, r = a.site_token({'id': sid, 'token': 'wrong'})
        self.assertFalse(r['ok'])
        self.assertEqual(self.read('site-%s.json' % sid)['token'], 'good')         # still the old one
        _, r = a.site_token({'id': sid, 'token': 'newer'})
        self.assertTrue(r['ok'])
        self.assertEqual(self.read('site-%s.json' % sid), {'token': 'newer'})
        self.assertTrue(a._reader().ready('site:' + sid)[0])
        _, r = a.site_delete({'id': sid})
        self.assertTrue(r['ok'])
        self.assertEqual((a._sites(), self.read('site-%s.json' % sid)), ([], None))
        self.assertNotIn('site:' + sid, a.local['reads'])

    def test_the_rules_know_the_kind(self):
        a = self.app()
        with mock.patch.object(a, '_admin_did', side_effect=lambda fn: (200, {'rules': None})) as did:
            a.set_rules({'banned_kinds': ['sites', 'gmail', 'site:x']})
        self.assertTrue(did.called)

    def test_an_own_notion_token_moves_where_the_reader_finds_it(self):
        self.write('config.json', {'email': 'a@b.c', 'notion_token': 'ntn_old'})
        a = self.app()
        self.assertNotIn('notion_token', self.read('config.json'))
        self.assertEqual(self.read('notion.json'), {'way': 'token', 'token': 'ntn_old'})
        self.assertEqual(readers.Notion(tools.Reader(self.folder, self.home).env).found()[:3:2], ('ntn_old', 'own'))

    def test_a_notion_token_that_does_not_read_is_not_kept(self):
        a = self.app()
        with mock.patch.object(readers.Notion, 'call', side_effect=OSError('401')):
            _, r = a.set_notion({'token': 'ntn_bad'})
        self.assertFalse(r['ok'])
        self.assertIsNone(self.read('notion.json'))
        with mock.patch.object(readers.Notion, 'call', return_value={}):
            _, r = a.set_notion({'token': 'ntn_good'})
        self.assertTrue(r['ok'])
        self.assertEqual(a._notion().way(), 'token')
        a.set_notion({'token': ''})
        self.assertEqual(a._notion().way(), '')


class Notion(Tmp):
    """Notion's MCP server, answered by a stand-in opener: what was asked is noted, what it answers is said here."""
    def opener(self, answers):
        asked = []

        def open_(req, timeout=None):
            body = req.data.decode() if req.data else ''
            asked.append((req.full_url, dict(req.header_items()), body))
            status, headers, data = answers(req.full_url, body, dict(req.header_items()))
            if status >= 300:
                import urllib.error
                raise urllib.error.HTTPError(req.full_url, status, 'x', headers, io.BytesIO(data))
            return _Resp(status, headers, data)
        return open_, asked

    def test_three_ways_in_order(self):
        own = notion_mcp.Own(self.folder)
        env = {'config': {}, 'team': {'notion_token': 'team_t'}, 'notion_own': own}
        self.assertEqual(readers.Notion(env).found()[2], 'team')
        own.keep_token('mine')
        self.assertEqual(readers.Notion(dict(env, notion_own=notion_mcp.Own(self.folder))).found()[:3:2], ('mine', 'own'))
        notion_mcp.Own(self.folder)._write({'way': 'oauth', 'access': 'a', 'refresh': 'r', 'until': time.time() + 100, 'client_id': 'c'})
        self.assertEqual(readers.Notion(dict(env, notion_own=notion_mcp.Own(self.folder))).found()[:3:2], ('', 'oauth'))
        notion_mcp.Own(self.folder)._write({'way': 'oauth', 'expired': True, 'client_id': 'c'})
        n = readers.Notion(dict(env, notion_own=notion_mcp.Own(self.folder)))
        self.assertEqual(n.found()[2], 'team')                     # an authorization that ran out is not used
        self.assertEqual(readers.Notion(dict(env, team={}, notion_own=notion_mcp.Own(self.folder))).ready(), (False, '授权过期了，Agent 现在查不到 Notion'))

    def test_authorizing_registers_once_and_keeps_the_tokens(self):
        def answers(url, body, h):
            if url.endswith('/register'):
                return 201, {}, json.dumps({'client_id': 'cid'}).encode()
            if url.endswith('/token'):
                form = urllib.parse.parse_qs(body)
                self.assertEqual(form['grant_type'], ['authorization_code'])
                self.assertEqual(form['client_id'], ['cid'])
                self.assertTrue(form['code_verifier'][0])
                return 200, {}, json.dumps({'access_token': 'A1', 'refresh_token': 'R1', 'expires_in': 3600, 'workspace_name': '团队'}).encode()
            raise AssertionError(url)
        open_, asked = self.opener(answers)
        own = notion_mcp.Own(self.folder, opener=open_)
        url, keep = own.start('http://127.0.0.1:8765', 'coteam3notion.s')
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.assertEqual((q['client_id'], q['redirect_uri'], q['code_challenge_method'], q['resource']),
                         (['cid'], ['http://127.0.0.1:8765/index.html'], ['S256'], [notion_mcp.MCP]))
        own.start('http://127.0.0.1:8765', 'coteam3notion.t')
        self.assertEqual(sum(1 for u, _, _ in asked if u.endswith('/register')), 1)        # registered once for this address
        self.assertEqual(own.finish('code', keep), '团队')
        kept = own.read(fresh=True)
        self.assertEqual((kept['way'], kept['access'], kept['refresh']), ('oauth', 'A1', 'R1'))

    def test_renewing_and_running_out(self):
        state = {'refresh': 'R1'}

        def answers(url, body, h):
            form = urllib.parse.parse_qs(body)
            if form.get('refresh_token') != [state['refresh']]:
                return 400, {}, b'{"error":"invalid_grant"}'
            state['refresh'] = 'R2'
            return 200, {}, json.dumps({'access_token': 'A2', 'refresh_token': 'R2', 'expires_in': 3600}).encode()
        open_, asked = self.opener(answers)
        own = notion_mcp.Own(self.folder, opener=open_)
        own._write({'way': 'oauth', 'client_id': 'c', 'access': 'A1', 'refresh': 'R1', 'until': time.time() - 1})
        self.assertEqual(own.access(), 'A2')
        self.assertEqual(own.read(fresh=True)['refresh'], 'R2')
        self.assertEqual(own.access(), 'A2')                       # good for an hour: not renewed again
        self.assertEqual(len(asked), 1)
        own._write(dict(own.read(fresh=True), until=0, refresh='R-old'))
        with self.assertRaises(notion_mcp.Expired):
            own.access()
        self.assertTrue(own.expired())

    def test_search_and_fetch_through_the_server(self):
        def answers(url, body, h):
            m = json.loads(body)
            if m['method'] == 'initialize':
                return 200, {'Mcp-Session-Id': 'S1', 'Content-Type': 'application/json'}, json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': {}}).encode()
            self.assertEqual(h.get('Mcp-session-id'), 'S1')
            if m['method'] == 'notifications/initialized':
                return 202, {}, b''
            if m['method'] == 'tools/list':
                tools_ = [{'name': 'notion-search'}, {'name': 'notion-connector-search'}, {'name': 'notion-fetch'}, {'name': 'notion-update-page'}]
                return 200, {'Content-Type': 'text/event-stream'}, ('event: message\ndata: %s\n\n' % json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': {'tools': tools_}})).encode()
            self.assertEqual(m['method'], 'tools/call')
            self.assertIn(m['params']['name'], ('notion-search', 'notion-fetch'))
            return 200, {'Content-Type': 'application/json'}, json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': {
                'content': [{'type': 'text', 'text': '%s:%s' % (m['params']['name'], json.dumps(m['params']['arguments'], ensure_ascii=False))}]}}).encode()
        open_, asked = self.opener(answers)
        own = notion_mcp.Own(self.folder, opener=open_)
        own._write({'way': 'oauth', 'client_id': 'c', 'access': 'A1', 'refresh': 'R1', 'until': time.time() + 600})
        s = notion_mcp.Session(own)
        got = s.search('周报', '2026-12-01')
        self.assertTrue(got.startswith('notion-search:'))
        self.assertEqual(json.loads(got.split(':', 1)[1])['filters'], {'last_edited_date_range': {'start_date': '2026-12-01'}})
        self.assertTrue(s.fetch('https://www.notion.so/x-0123').startswith('notion-fetch:'))
        self.assertTrue(all(h.get('Authorization') == 'Bearer A1' for u, h, _ in asked))

    def test_the_agents_tools_use_the_account_way(self):
        notion_mcp.Own(self.folder)._write({'way': 'oauth', 'client_id': 'c', 'access': 'A1', 'refresh': 'R1', 'until': time.time() + 600})
        r = tools.Reader(self.folder, self.home)
        self.assertIn('search_notion', [t['name'] for t in r.tools()])
        with mock.patch.object(notion_mcp.Session, 'search', return_value='页面 A') as search, \
                mock.patch.object(notion_mcp.Session, 'fetch', return_value='正文') as fetch:
            self.assertEqual(r.call('search_notion', {'query': '周报'}), '页面 A')
            self.assertEqual(r.call('read_notion', {'page': 'https://notion.so/x'}), '正文')
        search.assert_called_once_with('周报', '', '')
        fetch.assert_called_once_with('https://notion.so/x')


class _Resp:
    def __init__(self, status, headers, data):
        self.status, self.headers, self._data = status, _Headers(headers), data

    def read(self, n=-1):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Headers(dict):
    def get(self, k, d=None):
        for key, v in self.items():
            if key.lower() == k.lower():
                return v
        return d


if __name__ == '__main__':
    unittest.main()
