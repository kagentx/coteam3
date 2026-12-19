"""Its owner's own Notion connection: an integration token they paste, or their Notion account, authorized in the
browser ("用 Notion 账号授权").

The account way goes through Notion's own MCP server (mcp.notion.com): this program registers itself there as a
client with no secret (dynamic registration), sends the browser to Notion's consent page with a PKCE challenge, and
takes the code that comes back to its own page (…/index.html, as for Google) for a token. No client secret is needed,
so a team that runs its own relay connects the same way. That token is good for the MCP server only, not for Notion's
REST API: with it the agent's two Notion tools call the server's search and fetch tools.

    notion.json (keychain.Doc: one keychain item on a Mac)
        {'way': 'token', 'token': '...'}
        {'way': 'oauth', 'client_id', 'redirect', 'access', 'refresh', 'until', 'workspace', 'at', 'expired'}

An access token lasts hours and is renewed here; each renewal also renews the refresh token, so two programs that
renew at once (the app, and the reader beside an assistant) would undo each other: renewing is done under a lock,
and what is kept is read again under it."""
import base64
import contextlib
import fcntl
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from . import lang
from .keychain import Doc

SERVER = 'https://mcp.notion.com'
MCP = SERVER + '/mcp'
AUTHORIZE, TOKEN, REGISTER = SERVER + '/authorize', SERVER + '/token', SERVER + '/register'
CALLBACK = '/index.html'        # where Notion sends the browser back to: this program's own page
MARK = 'coteam3notion.'         # how the page knows the return is Notion's
VERSION = '2025-06-18'          # of the MCP protocol


class NotionError(RuntimeError):
    pass


class Expired(NotionError):
    """The authorization does not hold any more: its owner authorizes again."""


def _post(url, form=None, body=None, headers=None, timeout=20, opener=None):
    """-> (status, headers, bytes). form: sent as a form; body: as JSON."""
    data = urllib.parse.urlencode(form).encode() if form is not None else json.dumps(body).encode() if body is not None else None
    h = dict(headers or {})
    h.setdefault('Content-Type', 'application/x-www-form-urlencoded' if form is not None else 'application/json')
    req = urllib.request.Request(url, data=data, headers=h, method='POST')
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
            return getattr(r, 'status', 200), r.headers, r.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        raw = e.read(2000) or b''
        e.close()
        return e.code, e.headers, raw
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise NotionError(lang.t('连不上 Notion：{why}', why=str(getattr(e, 'reason', e))[:120])) from None


def _json(raw):
    try:
        d = json.loads(raw.decode('utf-8', 'replace'))
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _said(d, raw):
    return str(d.get('error_description') or d.get('error') or raw.decode('utf-8', 'replace'))[:200]


def challenge():
    """(verifier, S256 challenge) for one authorization."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode('ascii').rstrip('=')


class Own:
    """The owner's own Notion connection, kept in notion.json (see above)."""
    def __init__(self, folder, vault=None, opener=None):
        self.folder, self.opener = folder, opener
        self.doc = Doc(folder, 'notion.json', vault)
        self._memo = None           # what was read last: the page asks often, and each read may be a keychain lookup

    def read(self, fresh=False):
        if fresh or self._memo is None:
            d = self.doc.read()
            self._memo = d if d.get('way') in ('token', 'oauth') else {}
        return self._memo

    def _write(self, d):
        self.doc.write(d)
        self._memo = None

    def way(self):
        """'oauth', 'token', or '' when there is no own connection."""
        return self.read().get('way', '')

    def expired(self):
        d = self.read()
        return d.get('way') == 'oauth' and bool(d.get('expired'))

    def keep_token(self, token):
        self._write({'way': 'token', 'token': token} if token else {})

    def forget(self):
        self._write({})

    # ---- authorizing in the browser ----
    def register(self, redirect):
        """A client id for this redirect address, registered once (it has no secret)."""
        known = Doc(self.folder, 'notion-client.json').read()          # nothing secret: a plain file
        if known.get(redirect):
            return known[redirect]
        status, _, raw = _post(REGISTER, body={'client_name': 'Co Team 3', 'redirect_uris': [redirect],
                                               'grant_types': ['authorization_code', 'refresh_token'],
                                               'response_types': ['code'], 'token_endpoint_auth_method': 'none'}, opener=self.opener)
        d = _json(raw)
        if status >= 300 or not d.get('client_id'):
            raise NotionError(lang.t('Notion 没有接受这个应用的登记（{status}）：{said}', status=status, said=_said(d, raw)))
        known[redirect] = d['client_id']
        Doc(self.folder, 'notion-client.json').write(known)
        return d['client_id']

    def start(self, origin, state):
        """-> (the address of Notion's consent page, what has to be kept until the browser comes back)."""
        redirect = origin.rstrip('/') + CALLBACK
        client_id = self.register(redirect)
        verifier, code_challenge = challenge()
        url = AUTHORIZE + '?' + urllib.parse.urlencode({
            'response_type': 'code', 'client_id': client_id, 'redirect_uri': redirect, 'state': state,
            'code_challenge': code_challenge, 'code_challenge_method': 'S256', 'resource': MCP})
        return url, {'client_id': client_id, 'redirect': redirect, 'verifier': verifier}

    def finish(self, code, began):
        """The code Notion sent back -> the workspace's name ('' when it is not said). Keeps the authorization."""
        status, _, raw = _post(TOKEN, form={'grant_type': 'authorization_code', 'code': code, 'redirect_uri': began['redirect'],
                                            'client_id': began['client_id'], 'code_verifier': began['verifier'], 'resource': MCP},
                               opener=self.opener)
        t = _json(raw)
        if status >= 300 or not t.get('access_token'):
            raise NotionError(lang.t('Notion 没有给出授权（{status}）：{said}', status=status, said=_said(t, raw)))
        workspace = str(t.get('workspace_name') or '')
        self._write(self._kept(t, began['client_id'], began['redirect'], workspace))
        return workspace

    @staticmethod
    def _kept(t, client_id, redirect, workspace, old=None):
        return {'way': 'oauth', 'client_id': client_id, 'redirect': redirect, 'access': t['access_token'],
                'refresh': t.get('refresh_token') or (old or {}).get('refresh', ''),
                'until': time.time() + int(t.get('expires_in') or 3600) - 60, 'workspace': workspace,
                'at': (old or {}).get('at') or time.time(), 'expired': False}

    @contextlib.contextmanager
    def _locked(self):
        with open(os.path.join(self.folder, 'notion.lock'), 'a') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def access(self, renew=False):
        """A token the MCP server takes now, renewed when it is (about to be) out of date. Raises Expired."""
        d = self.read(fresh=renew)
        if d.get('way') != 'oauth':
            raise NotionError(lang.t('没有用 Notion 账号授权'))
        if d.get('expired'):
            raise Expired(lang.t('Notion 的授权过期了'))
        if not renew and d.get('until', 0) > time.time():
            return d['access']
        with self._locked():
            now = self.read(fresh=True)           # another program may have renewed it meanwhile
            if now.get('way') != 'oauth':
                raise NotionError(lang.t('没有用 Notion 账号授权'))
            if now.get('access') != d.get('access') and now.get('until', 0) > time.time():
                return now['access']
            if not now.get('refresh'):
                self._write(dict(now, expired=True))
                raise Expired(lang.t('Notion 的授权过期了'))
            status, _, raw = _post(TOKEN, form={'grant_type': 'refresh_token', 'refresh_token': now['refresh'],
                                                'client_id': now['client_id'], 'resource': MCP}, opener=self.opener)
            t = _json(raw)
            if status in (400, 401) or (status < 300 and not t.get('access_token')):
                self._write(dict(now, expired=True))
                raise Expired(lang.t('Notion 的授权过期了：{said}', said=_said(t, raw)))
            if status >= 300:
                raise NotionError(lang.t('续期没有成功（{status}）：{said}', status=status, said=_said(t, raw)))
            self._write(self._kept(t, now['client_id'], now.get('redirect', ''), now.get('workspace', ''), now))
            return t['access_token']


class Session:
    """Calls to Notion's MCP server with its owner's authorization: one session per reader."""
    def __init__(self, own, opener=None):
        self.own, self.opener = own, opener or own.opener
        self.sid, self.names, self.n = '', None, 0

    def _send(self, message, renewed=False):
        token = self.own.access(renew=renewed)
        h = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json, text/event-stream',
             'MCP-Protocol-Version': VERSION}
        if self.sid:
            h['Mcp-Session-Id'] = self.sid
        status, hdrs, raw = _post(MCP, body=message, headers=h, timeout=40, opener=self.opener)
        if status == 401 and not renewed:
            return self._send(message, True)
        if status == 401:
            raise Expired(lang.t('Notion 的授权过期了'))
        if status == 404 and self.sid and message.get('method') != 'initialize':     # the session ended over there
            self.sid, self.names = '', None
            raise NotionError(lang.t('Notion 那边的会话结束了，请再试一次'))
        if status >= 300:
            raise NotionError(lang.t('Notion 回答 {status}：{said}', status=status, said=raw.decode('utf-8', 'replace')[:200]))
        if hdrs is not None and hdrs.get('Mcp-Session-Id'):
            self.sid = hdrs.get('Mcp-Session-Id')
        if 'id' not in message:
            return {}
        kind = (hdrs.get('Content-Type', '') if hdrs is not None else '') or ''
        found = None
        if 'event-stream' in kind:
            for line in raw.decode('utf-8', 'replace').splitlines():
                if line.startswith('data:'):
                    d = _json(line[5:].strip().encode())
                    if d.get('id') == message['id']:
                        found = d
        else:
            found = _json(raw)
        if not found:
            raise NotionError(lang.t('Notion 的回答看不懂'))
        if found.get('error'):
            raise NotionError('Notion：%s' % str((found['error'] or {}).get('message', found['error']))[:200])
        return found.get('result') or {}

    def _rpc(self, method, params=None):
        self.n += 1
        return self._send({'jsonrpc': '2.0', 'id': self.n, 'method': method, 'params': params or {}})

    def _open(self):
        if self.names is not None:
            return
        self._rpc('initialize', {'protocolVersion': VERSION, 'capabilities': {}, 'clientInfo': {'name': 'coteam3', 'version': '1'}})
        self._send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        self.names = [t.get('name', '') for t in self._rpc('tools/list').get('tools') or []]

    def _name(self, end):
        """The server's tool for searching or fetching ('notion-search', or 'search' should it be renamed)."""
        for n in self.names or []:
            if (n == end or n.endswith('-' + end)) and 'connector' not in n:
                return n
        raise NotionError(lang.t('Notion 那边没有「{tool}」这个工具', tool=end))

    def call(self, end, args):
        self._open()
        r = self._rpc('tools/call', {'name': self._name(end), 'arguments': args})
        text = '\n'.join(c.get('text', '') for c in r.get('content') or [] if c.get('type') == 'text').strip()
        if r.get('isError'):
            raise NotionError(text[:300] or lang.t('Notion 没有查成'))
        return text

    def search(self, query, after='', before=''):
        args = {'query': query or '', 'page_size': 25}
        if after or before:
            args['filters'] = {'last_edited_date_range': dict(([('start_date', after)] if after else []) + ([('end_date', before)] if before else []))}
            if not query:
                args['sort'] = 'last_edited'
        return self.call('search', args)

    def fetch(self, page):
        return self.call('fetch', {'id': page})
