"""Co Team 3 in a browser: the app's own page, served by the relay, for whoever did not install the Mac app.

Nothing of the page is written twice. Every person who logs in in a browser gets the app's own core here (WebApp, the
App of coteam3/app.py), and the page asks it what it asks the core on a Mac: /api/state, /api/ask, /api/confirm. What
the core then asks the relay is not sent over the network: it is handed to the relay's own `dispatch` within this
process (LocalClient), as the logged-in person, under the same rules as an app's requests. A browser gets no way
round them.

What the core does differently here (WebApp), and nothing more:
  - No assistant drafts here: no tool is run or looked for, and nothing on this computer is read for a draft.
  - It never says "this is the computer its owner drafts on" (the relay's device). So logging in in a browser never
    stops a Mac, and a person whose team list names no computer at all is one who only uses the browser.
  - Such a person writes their answers themselves: each question that comes in gets an empty draft (the page's
    "answer it yourself"), and their card says they are here while the page is open.
  - A person with a Mac: the Mac drafts, and writes how far it is and the card. Here every question waiting for
    them may still be answered by hand; the Mac sees it answered and drops its draft.

What a core keeps while its person uses the page (the conversations as the relay gave them, opened) is in a folder
of its own under a temporary one, not where the relay keeps its database, and it is deleted when nobody used it for
a while (IDLE) or the relay starts again. The next request takes everything again from the relay. So what was said
is kept encrypted where it is kept for good, as before.

Who a browser is: a cookie that holds the relay's login token, which the page's script cannot read (HttpOnly), that
is not sent along with what another site makes a browser ask (SameSite=Lax), and goes over HTTPS only (Secure) where
the page is reached over HTTPS. Whatever changes something must come from this page itself (Origin) and be JSON.
The page may run only its own script (a nonce in the Content-Security-Policy)."""
import base64
import re
import hashlib
import json
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, unquote, urlparse

_HERE = os.path.dirname(os.path.abspath(__file__))
for _root in (os.path.dirname(_HERE), _HERE):       # coteam3/ is beside relay/ in the repository, beside this file in the image
    if os.path.isdir(os.path.join(_root, 'coteam3')) and _root not in sys.path:
        sys.path.insert(0, _root)
        break

from coteam3 import PROTOCOL, __version__, lang, relaybox, talk  # noqa: E402
from coteam3.app import App  # noqa: E402

STATIC = os.path.join(os.path.dirname(relaybox.__file__), 'static')
COOKIE, PRE = 'ct3', 'ct3pre'       # the login token; before logging in, which core a browser has (it holds the address a code went to)
IDLE = 15 * 60                      # a core nobody asked anything for so long is put away (its folder deleted)
PRE_MAX = 500                       # cores of browsers that did not log in: the oldest go when there are more
PRE_LIMIT = (60, 3600)              # such cores one place may have made in an hour (a browser keeps its own in a cookie)
SESSION_AGE = 90 * 86400
HOST = re.compile(r'^[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?$')     # what a Host header may be to go into the install script
AGENT = 'coteam3-agent-macos-arm64.tar.gz'
# the Mac app (desktop-app/scripts/release.sh makes it): kept in the web's dist folder too; /download/mac is the newest
APP_FILE = re.compile(r'^Co-Team-3-(\d+(?:\.\d+){1,3})-arm64\.dmg$')      # the small agent program (relay/agent.sh makes it); kept in the web's dist folder
INSTALL = r'''#!/bin/sh
# @L1@
# @L2@
# @L3@ launchctl bootout gui/$(id -u)/com.coteam3.agent; rm -rf ~/.coteam3/agent ~/Library/LaunchAgents/com.coteam3.agent.plist
set -eu
CODE="${1:-}"
WEB='@WEB@'
RELAY='@RELAY@'
[ "$(uname -s)" = Darwin ] || { echo "@L4@"; exit 1; }
[ "$(uname -m)" = arm64 ] || { echo "@L5@"; exit 1; }
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
echo "@L6@"
curl -fsSL "$WEB/agent/@AGENT@" -o "$TMP/agent.tgz"
mkdir -p "$TMP/agent"
tar -xzf "$TMP/agent.tgz" -C "$TMP/agent"
launchctl bootout "gui/$(id -u)/com.coteam3.agent" 2>/dev/null || true
PY="$TMP/agent/python/bin/python3"
if [ -n "$CODE" ]; then
  COTEAM3_RELAY="$RELAY" "$PY" -I -B "$TMP/agent/core/run.py" --connect "$CODE"
fi
COTEAM3_RELAY="$RELAY" "$PY" -I -B "$TMP/agent/core/run.py" --install-agent
echo "@L7@"
'''            # how long the browser keeps the cookie (the relay ends a login nobody used for long anyway)
# what may be done in a browser. Everything else is the Mac's (drafting tools, what an assistant may read, a quick key)
DOES = {'agent-code', 'login-start', 'login-finish', 'logout', 'create-team', 'join-team', 'name', 'invite', 'uninvite', 'role', 'remove',
        'rules', 'ask', 'follow', 'draft', 'confirm', 'hide', 'delete', 'seen', 'guide', 'usage', 'lang', 'apply', 'apply-mail'}
SHOWS = {'state', 'thread', 'conv', 'log'}
# the words of the script, in the language of the page that gave the command (agent_code; said in the terminal)
INSTALL_WORDS = {
    '@L1@': lang.N_('Co Team 3 的 Agent：装在这台 Mac 上，开机后在后台运行，替你查这台电脑上的资料、写草稿。界面在网页上：{web}'),
    '@L2@': lang.N_('装在 ~/.coteam3/agent，用 macOS 的登录项（launchd）开机运行，日志在 ~/.coteam3/agent.log。'),
    '@L3@': lang.N_('卸载：'),
    '@L4@': lang.N_('现在只能装在 Mac 上。'),
    '@L5@': lang.N_('现在只能装在 Apple 芯片（M1 及以后）的 Mac 上。'),
    '@L6@': lang.N_('正在下载 Co Team 3 的 Agent……'),
    '@L7@': lang.N_('装好了：这台 Mac 上的 Agent 已经在运行，开机后也会自动运行。回到网页（{web}）就能用。'),
}
ONLY_WEB = lang.N_('你没装 Mac 应用，没有 Agent 先写草稿。请直接写回答。')
ON_MAC = lang.N_('草稿在你的 Mac 上，那台电脑现在没开（或者 Co Team 3 没在运行），这里看不到。可以在这里直接写回答发出，Mac 上的草稿就不用了。')
MAC_OFF = lang.N_('你的 Mac 现在没开（或者 Co Team 3 没在运行），没法让 Agent 重写。可以在这里直接写回答。')
NOT_HERE = lang.N_('这件事要在 Mac 应用里做。')
MAC_NEEDED = lang.N_('你的 Mac 现在没开（或者 Co Team 3 没在运行）。这件事要它开着才能做。')
# the browser's own login: never the computer's; and the language, which is the account's (the Mac learns it from the relay)
MINE = {'login-start', 'login-finish', 'logout', 'create-team', 'join-team', 'agent-code', 'lang', 'apply', 'apply-mail'}
READ_WAIT, DO_WAIT = 5, 20          # how long a page waits for its computer to read, and to do something
VISIT = 30 * 60                     # a page that asked for nothing this long and asks again was opened again (counted: web_open)
FAILS = ('revise', 'confirm', 'draft', 'ask', 'follow')     # what is told apart when its Mac did not do it (web_mac_fail)


class LocalClient(relaybox.Client):
    """The relay, asked from within its own process: what an app would send over HTTPS is handed to `dispatch`, and
    what it answers comes back as it would over the network (as JSON, so that nothing is shared with the relay)."""

    def __init__(self, web, url, token='', ip=None):
        self.web, self.url, self.token, self.ip = web, url, token, ip or (lambda: '')

    def call(self, method, path, body=None, timeout=20):
        url, mod = urlparse(path), self.web.server
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        sent = json.loads(json.dumps(body)) if body is not None else {}
        try:
            _, value = mod.dispatch(self.web.relay, self.web.table, method, unquote(url.path), query, sent, self.token, self.ip(), __version__, PROTOCOL)
        except mod.Refuse as e:
            raise relaybox.Refused(e.status, e.code, e.message, dict(e.more, error=e.code, message=e.message)) from None
        except (ValueError, TypeError):
            raise relaybox.Refused(400, 'bad_request') from None
        return json.loads(json.dumps(value))


class _NoGoogle:
    @staticmethod
    def status():
        return {}


class NoReader:
    """Nothing on the relay's computer is anybody's material: no source to read, none to switch on."""
    google = _NoGoogle()

    def sources(self, shown=True):
        return []

    def usable(self):
        return []

    def labels(self, use):
        return []

    def tools(self):
        return []


class WebApp(App):
    """The core for one person in a browser (see the top of this file for what is different)."""
    NO_TOOL = ONLY_WEB
    looked = 0                          # when the page last asked for its state

    # ---- how it is used: counted at the relay, never what is said (server.Relay.event) ----
    def _looking(self):
        """The page asked for its state: its person uses the page today; and after a while without, it was opened again."""
        relay, now = self.web.relay, time.time()
        relay.saw(self.cfg['email'], 'web')
        if now - self.looked > VISIT:
            mac = 'on' if self.mac_on() else 'off' if self.has_mac() else 'none'
            relay.event(self.cfg['email'], self.cfg.get('team'), 'web', __version__, 'web_open', {'mac': mac})
        self.looked = now

    def chosen_lang(self):
        """What the relay keeps (as for usage_on): chosen on a Mac, it is the page's language at once."""
        return self.web.relay.lang_of(self.cfg['email']) if self.cfg.get('email') else ''

    def usage_on(self):
        """What the relay keeps: this core is the relay's own."""
        return not self.cfg.get('email') or self.web.relay.usage_on(self.cfg['email'])

    def _from(self):
        return 'web'

    def note(self, name, **props):
        """Written down at the relay at once: there is no computer here to keep it until it is sent."""
        if self.cfg.get('email'):
            self.web.relay.event(self.cfg['email'], self.cfg.get('team'), 'web', __version__, name, props)

    def _send_usage(self, now):
        pass

    def _not_done(self, path, why):
        """Something only its Mac does was asked for in the page, and the Mac did not do it: it was off, or did not answer."""
        self.web.relay.event(self.cfg['email'], self.cfg.get('team'), 'web', __version__, 'web_mac_fail',
                             {'what': path if path in FAILS else 'other', 'why': why})

    def __init__(self, web, folder, origin):
        self.web, self.origin, self.ip, self.used = web, origin, '', time.time()
        home = os.path.join(folder, 'home')         # nobody's own material: an empty folder
        os.makedirs(home, exist_ok=True)
        super().__init__(folder, home=home)

    # ---- where it differs from the Mac's ----
    def _client(self, url, token=''):
        return LocalClient(self.web, self.origin, token, lambda: self.ip)

    def _say_device(self, team, name=None):
        """Never "this is the computer I draft on". Only a new name is said (App.rename asks with one)."""
        if name:
            self.client.call('PUT', '/v1/teams/%s/name' % team, {'name': name})

    def has_mac(self):
        """Did this person ever use the Mac app in this team (the team's list names a computer of theirs)."""
        return bool((self.guard.members().get(self.key()) or {}).get('device')) if self.configured() else False

    def _standing(self):
        """In the team is enough: a browser is not one of the computers the team's list chooses between."""
        return 'in' if self.configured() and self.key() in self.guard.members() else 'out'

    def me(self):
        """The name the team's list has for this person: a browser keeps none of its own."""
        m = self.guard.members().get(self.key()) if self.configured() else None
        return (m or {}).get('name') or super().me()

    def tool(self):
        return None

    def tool_model(self, tool):
        return ''

    def _tools(self):
        return []

    def _try_tools(self, only=None, now=None):
        pass

    def _reader(self):
        return NoReader()

    def _settle(self):
        pass

    def _work(self, now, only=None):
        """Someone with a Mac: its agent drafts there; here each question gets an empty draft that says so, and
        nothing is written to the relay about it. Someone without: the drafts the core writes with no tool, which
        are empty and say to answer by hand (NO_TOOL), and how far it is is said to the asker as usual."""
        if self._standing() != 'in':
            return
        if not self.has_mac():
            return super()._work(now, only)
        mine, changed = self.key(), False
        for conv in self._convs():
            if talk.slug(conv['to']) != mine or only and not only(conv['id']):
                continue
            wait = talk.pending(conv)
            with self.lock:
                self._tidy(conv, [q['id'] for q in wait])
                covered = self._covered()
                for q in wait:
                    if q['id'] not in covered:
                        self.local['drafts'][q['id']] = {'conv': conv['id'], 'covers': [q['id']], 'text': '', 'auto': '', 'unsure': [],
                                                         'keywords': [], 'note': lang.t(ON_MAC), 'edited': False, 'at': now, 'tool': None,
                                                         'model': '', 'calls': [], 'sources': [], 'denied': [], 'cost': None,
                                                         'seconds': None, 'failed': False, 'held': '', 'mac': True}
                        changed = True
        if changed:
            with self.lock:
                self._keep()

    def _browsers(self):
        pass                # the Mac answers what a browser asks; this core is the one that asks

    # ---- someone with a Mac: its drafts, asked through the relay (server.Relay.mac_ask) ----
    def _mac(self, method, what, query=None, body=None, wait=DO_WAIT):
        """-> the Mac's answer {'status', 'value'}, or None (no Mac of theirs is on now, or it did not answer)."""
        if not self.has_mac():
            return None
        return self.web.relay.mac_ask(self.cfg['team'], self.cfg['email'], method, what, query, body, wait)

    def mac_on(self):
        """Is the Mac this person drafts on waiting for what a browser asks, now (without asking it anything)."""
        return self.has_mac() and self.web.relay.mac_here(self.cfg['team'], self.cfg['email'])

    def _beat(self, now, force=False):
        """The card is written by the Mac of whoever has one; here only for someone without."""
        if not self.has_mac():
            super()._beat(now, force)

    def state(self):
        d = super().state()
        d['web'] = True
        if d.get('stage') == 'login':       # the relay is the one this page is on: no other to choose
            d.update(official=True, own=False, relay='')
        if d.get('stage') == 'team':        # is there a Mac app to download here (/download/mac)
            d['download'] = bool(self.web.newest_app())
        if d.get('stage') == 'in':
            d['mac'] = self.has_mac()
            d['mac_on'] = False
            if not d['mac']:            # asking oneself is trying one's own agent: there is none
                d['colleagues'] = [c for c in d['colleagues'] if not c['me']]
        return d

    def login_start(self, b):
        return super().login_start(dict(b, relay=self.origin))         # this relay, whatever the page says

    def handle(self, method, path, query, body, heard=''):
        """The page's requests. Someone whose Mac is on: everything but logging in here is the Mac's to answer, as
        its own page would be answered (the browser is a window of that computer: what is changed in one shows in
        the other). Else this core answers what can be done here, and nothing of a Mac."""
        if (method, path) == ('POST', 'agent-code'):
            return self.agent_code()
        if (method, path) == ('GET', 'state') and self.logged_in():
            self._looking()
        late = False                    # its Mac was on, and did not answer in time
        if path not in MINE and self.mac_on():
            got = self._mac(method, path, query, body, READ_WAIT if method == 'GET' else DO_WAIT)
            if got:
                value = got['value']
                if path == 'state' and got['status'] == 200:
                    lang.within(self)
                    self._heard(heard)          # the page's words in this browser's language (what the Mac wrote stays in its own)
                    value = dict(value, web=True, mac=True, mac_on=True, lang=self.lang())
                if path == 'confirm' and got['status'] == 200:
                    self.aside(self._sync_soon)
                return got['status'], value
            late = method == 'POST'
            if late:
                self._not_done(path, 'timeout')
        if method == 'POST' and path not in DOES or method == 'GET' and path not in SHOWS:
            lang.within(self)
            self._heard(heard)              # refused here: said in this browser's language, as the core would say it
            if self.has_mac():          # what only its Mac does, and it is not on
                if method == 'POST' and not late:
                    self._not_done(path, 'off')
                return 409, {'error': lang.t(MAC_OFF if path == 'revise' else MAC_NEEDED)}
            return 404, {'error': lang.t(NOT_HERE)}
        return super().handle(method, path, query, body, heard)

    def agent_code(self):
        """The command that installs the small agent program on its owner's Mac, logged in as them with a one-time
        code (server.Relay.connect_code), and in their team."""
        if not self.logged_in():
            return 409, {'error': lang.t('先登录')}
        code, said = self.web.relay.connect_code(self.cfg['email']), self.lang()
        # the script says what it does in this page's language; Chinese is what it says unless told (quoted: zsh takes ? for a pattern)
        url = '%s/agent/install.sh' % self.origin if said == 'zh' else "'%s/agent/install.sh?lang=%s'" % (self.origin, said)
        return 200, {'ok': True, 'minutes': 10, 'command': 'curl -fsSL %s | sh -s -- %s' % (url, code)}

    def _sync_soon(self):
        """The Mac sent the answer: it is here as soon as it reached the relay."""
        for _ in range(5):
            time.sleep(1)
            try:
                if self.box and self.box.sync():
                    return
            except relaybox.BoxError:
                return

    def resume(self, token, email):
        """A browser that logged in before (the cookie), with no core here now (put away, or the relay started
        again): as logging in would leave it, without a code."""
        with self.lock:
            self.cfg.update(relay=self.origin, email=email, token=token)
            self._save('config.json', self.cfg)
            self._open_box()
        mine = self.client.me()
        teams = [t['id'] for t in mine['teams']]
        with self.lock:
            if mine.get('id'):
                self.cfg['uid'] = mine['id']
            self._mine_seen = mine
            self._save('config.json', self.cfg)
        if teams:
            self._enter(teams[0])
        else:
            self._open_box()


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class Web:
    """The page for a browser, and a core for each browser that asks (see the top of this file). `server` is the
    relay's own module (server.py), whose `dispatch` the cores' requests go to."""

    def __init__(self, relay, server, folder=None, idle=IDLE):
        self.relay, self.server, self.idle = relay, server, idle
        self.url = ''                    # where people open it (--web-url): said in invitation mails
        self.api_url = ''                # the relay's own address for programs (--web-api-url), when not the page's
        self.dist = os.path.join(os.path.dirname(relay.path), 'dist')       # where the agent's bundle is put
        self.background = True          # each core looks at the relay by itself (tests look for them: False)
        self.table = server.table_of(relay)
        self.root = folder or os.path.join(tempfile.gettempdir(), 'coteam3-web')
        shutil.rmtree(self.root, ignore_errors=True)        # what a run before this one left: its people take it again
        os.makedirs(self.root, mode=0o700, exist_ok=True)
        self.apps = {}                  # 'u' + digest of the login token, or 'p' + a browser's own id -> WebApp
        self._gone = []                 # [(when, folder)] of cores put away: their folders, deleted a little later
        self.lock = threading.RLock()
        with open(os.path.join(STATIC, 'index.html'), encoding='utf-8') as f:
            self.page = lang.page(f.read())
        self._stop = threading.Event()
        threading.Thread(target=self._sweep, daemon=True).start()

    def close(self):
        self._stop.set()
        with self.lock:
            for key in list(self.apps):
                self._drop(key)

    # ---- one request ----
    def serve(self, h, method, path, query, body):
        if path.startswith('/api/'):
            return self.api(h, method, path[len('/api/'):], query, body)
        if method == 'GET' and path in ('/', '/index.html'):
            nonce = base64.b64encode(os.urandom(18)).decode()
            html = self.page.replace('<script>', '<script nonce="%s">' % nonce, 1)
            policy = ("default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                      "base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % nonce)
            return h.answer(200, html.encode('utf-8'), 'text/html; charset=utf-8', headers=[('Content-Security-Policy', policy)])
        if method == 'GET' and path == '/agent/install.sh':
            # where it was fetched from: the address set (--web-url), else the request's host, if it is a host name at
            # all (it is written into a script someone runs: nothing else of theirs may get into it)
            secure = (h.headers.get('X-Forwarded-Proto') or '').lower() == 'https'
            host = h.headers.get('Host') or ''
            if not self.url and not HOST.match(host):
                return h.answer(400, {'error': 'bad_host'})
            web = self.url.rstrip('/') or '%s://%s' % ('https' if secure else 'http', host)
            said = lang.known(query.get('lang')) or 'zh'
            text = INSTALL
            for mark, words in INSTALL_WORDS.items():
                text = text.replace(mark, lang.t(words, said, web='@WEB@' if mark == '@L1@' else '${WEB}'))
            text = text.replace('@WEB@', web).replace('@RELAY@', self.api_url or web).replace('@AGENT@', AGENT)
            if h.command == 'GET':          # someone is installing the small agent program (counted by the day, nothing else)
                self.relay.count('', 'dl_agent')
            return h.answer(200, text.encode('utf-8'), 'text/plain; charset=utf-8')
        if method == 'GET' and path == '/agent/latest.json':
            # what an installed program asks, every few hours: the newest agent (relay/agent.sh says it), and the newest Mac app
            try:
                with open(os.path.join(self.dist, 'agent.json'), encoding='utf-8') as f:
                    agent = json.load(f)
            except (OSError, ValueError):
                agent = None
            app = self.newest_app()
            return h.answer(200, {'agent': agent, 'app': {'version': app[0], 'path': '/download/mac'} if app else None})
        if method == 'GET' and path == '/download/mac':
            app = self.newest_app()
            if not app:
                raise self.server.Refuse(404, 'no_such')
            return h.answer(302, b'', 'text/plain; charset=utf-8', headers=[('Location', '/download/' + app[1])])
        if method == 'GET' and path.startswith('/download/') and APP_FILE.match(path[len('/download/'):]):
            if h.command == 'GET' and os.path.isfile(os.path.join(self.dist, path[len('/download/'):])):     # the Mac app downloaded (counted by the day, nothing else)
                self.relay.count('', 'dl_mac')
            return self.stream(h, os.path.join(self.dist, path[len('/download/'):]), 'application/x-apple-diskimage')
        if method == 'GET' and path == '/agent/' + AGENT:
            try:
                with open(os.path.join(self.dist, AGENT), 'rb') as f:
                    data = f.read()
            except OSError:
                raise self.server.Refuse(404, 'no_such') from None
            return h.answer(200, data, 'application/gzip')
        raise self.server.Refuse(404, 'no_such')

    def newest_app(self):
        """(version, file name) of the newest Mac app in the dist folder, by number; None when there is none."""
        found = sorted((tuple(int(x) for x in APP_FILE.match(n).group(1).split('.')), APP_FILE.match(n).group(1), n)
                       for n in (os.listdir(self.dist) if os.path.isdir(self.dist) else []) if APP_FILE.match(n))
        return (found[-1][1], found[-1][2]) if found else None

    def stream(self, h, path, kind):
        """A big file, sent a piece at a time: not read whole into the relay's memory."""
        try:
            f = open(path, 'rb')
        except OSError:
            raise self.server.Refuse(404, 'no_such') from None
        with f:
            h.status = 200
            h.send_response(200)
            h.send_header('Content-Type', kind)
            h.send_header('Content-Length', str(os.fstat(f.fileno()).st_size))
            h.send_header('Content-Disposition', 'attachment; filename="%s"' % os.path.basename(path))
            h.send_header('X-Content-Type-Options', 'nosniff')
            h.end_headers()
            if h.command != 'HEAD':
                shutil.copyfileobj(f, h.wfile, 1024 * 1024)

    def api(self, h, method, what, query, body):
        secure = (h.headers.get('X-Forwarded-Proto') or '').lower() == 'https'
        origin = '%s://%s' % ('https' if secure else 'http', h.headers.get('Host') or '')
        if method == 'POST':
            # from this page only: another site's page cannot make a browser send JSON here without asking first, and
            # its Origin is its own
            if 'application/json' not in (h.headers.get('Content-Type') or '') or h.headers.get('Origin') != origin:
                return h.answer(403, {'error': lang.t('只能从这个页面操作', lang.pick(h.headers.get('Accept-Language')) or 'zh')})
        elif method != 'GET':
            return h.answer(405, {'error': 'GET or POST'})
        try:
            jar = SimpleCookie(h.headers.get('Cookie') or '')
        except CookieError:
            jar = SimpleCookie()
        cookies = []
        app, key = self._app(jar, origin, secure, cookies, h.ip())
        app.ip, app.used = h.ip(), time.time()
        had = app.logged_in()
        out = app.handle(method, what, query, body if isinstance(body, dict) else {}, h.headers.get('Accept-Language') or '') or (404, {'error': 'no such thing'})
        if had != app.logged_in() or what == 'logout':
            if app.logged_in():         # logged in just now: the core is this login's from now on
                token = app.cfg['token']
                with self.lock:
                    self.apps.pop(key, None)
                    self.apps['u' + digest(token)] = app
                self._run(app)
                cookies.append(self._cookie(COOKIE, token, secure, SESSION_AGE))
                cookies.append(self._cookie(PRE, '', secure, 0))
            else:                       # logged out, or the relay ended the login: nothing of it stays here
                with self.lock:
                    self._drop(key)
                cookies.append(self._cookie(COOKIE, '', secure, 0))
        return h.answer(out[0], out[1], headers=cookies)

    def _app(self, jar, origin, secure, cookies, ip=''):
        """The core this browser has: its login's (from the cookie), else the one it began logging in with, else a
        new one. -> (core, key)"""
        token = jar[COOKIE].value if COOKIE in jar else ''
        if token:
            key = 'u' + digest(token)
            with self.lock:
                app = self.apps.get(key)
                if app:
                    return app, key
                try:
                    email = self.relay.who(token)
                except self.server.Refuse:
                    cookies.append(self._cookie(COOKIE, '', secure, 0))
                else:
                    app = self._new(origin)
                    try:
                        app.resume(token, email)
                    except relaybox.BoxError:
                        pass                # it says why on the page (it is logged in, and the relay said no to the rest)
                    self.apps[key] = app
                    self._run(app)
                    return app, key
        pre = jar[PRE].value if PRE in jar else ''
        with self.lock:
            app = self.apps.get('p' + pre) if pre else None
            if app:
                return app, 'p' + pre
            if ip and not self.relay.often.allow('pre|' + ip, *PRE_LIMIT):
                raise self.server.Refuse(429, 'too_often', 'Too many new pages from here in an hour.')
            pre = secrets.token_urlsafe(24)
            app = self.apps['p' + pre] = self._new(origin)
            prior = sorted((a.used, k) for k, a in self.apps.items() if k.startswith('p'))
            for _, k in prior[:max(0, len(prior) - PRE_MAX)]:
                self._drop(k)
        cookies.append(self._cookie(PRE, pre, secure, 3600))
        return app, 'p' + pre

    def _run(self, app):
        if self.background:
            app.start()

    def _new(self, origin):
        return WebApp(self, tempfile.mkdtemp(dir=self.root), origin)

    @staticmethod
    def _cookie(name, value, secure, age):
        return ('Set-Cookie', '%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax%s' % (name, value, age, '; Secure' if secure else ''))

    # ---- putting cores away ----
    def _drop(self, key):
        """Under the lock. Its folder goes a little later: its last look at the relay may still be on its way."""
        app = self.apps.pop(key, None)
        if app:
            app.stop()
            self._gone.append((time.time() + 30, app.dir))      # deleted by the sweep, not by a thread of its own each

    def _delete_gone(self, now):
        due, self._gone = [d for t, d in self._gone if t <= now], [(t, d) for t, d in self._gone if t > now]
        for d in due:
            shutil.rmtree(d, ignore_errors=True)

    def _sweep(self):
        while not self._stop.wait(60):
            now = time.time()
            with self.lock:
                for key in [k for k, a in self.apps.items() if now - a.used > self.idle]:
                    self._drop(key)
                self._delete_gone(now)

