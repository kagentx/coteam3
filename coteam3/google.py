"""Google, read-only: Gmail, Calendar and Sheets with the owner's own account.

The owner connects once from the settings page: the browser goes to Google's consent page and comes back to the
monitor's own page (`…/index.html?state=…&code=…`), and the refresh token is kept in the plugin's own folder, readable
by the owner only. It comes back to the page and not to the plugin's API because the monitor's cookie is
SameSite=Strict: a browser that Google sends back does not carry it on that first request, so an API address
answers "no token" (this is what happened with `…/api/ext/agent-team/google-callback`). The page itself needs no
cookie to load, and what the plugin's script on it then asks (`google-finish`) is a request from the monitor's own
page, which does carry the cookie. Mail, calendar and sheets are connected one by one, each with its own button and its own read-only
scope, so the owner can connect only some of them, and nothing here could change a mail, an event or a sheet.

The OAuth client (which application is asking) is not the owner's: it comes from `google-client.json` in the plugin's
folder, or from `team.json` in the shared repository. Both, and the connections, are kept in the keychain on a Mac
(keychain.Doc; `vault`: the name its items go by, None: files in the folder)."""
import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import lang
from .keychain import Doc

BASE = ('openid', 'email')
SERVICES = {            # each is connected on its own, and asks for its own read-only scope only
    'gmail': ('https://www.googleapis.com/auth/gmail.readonly',),
    'calendar': ('https://www.googleapis.com/auth/calendar.readonly',),
    'sheets': ('https://www.googleapis.com/auth/spreadsheets.readonly', 'https://www.googleapis.com/auth/drive.metadata.readonly'),
}
AUTH = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN = 'https://oauth2.googleapis.com/token'
CALLBACK = '/index.html'          # where Google sends the browser back to: the monitor's page (see above)
MARK = 'agentteam.'               # how the plugin's script on that page knows the return is its own
# The pages of Google's console where a team's admin makes the client, in the order the settings page lists them:
# a project, the four interfaces the readers below call, who may connect, and the client itself ("Desktop app": Google
# does not hold such a client to a port or a path on 127.0.0.1, and this program's port changes at each start).
CONSOLE = {
    'project': 'https://console.cloud.google.com/projectcreate',
    'apis': 'https://console.cloud.google.com/flows/enableapi?apiid=gmail.googleapis.com,calendar-json.googleapis.com,'
            'sheets.googleapis.com,drive.googleapis.com',
    'audience': 'https://console.cloud.google.com/auth/audience',
    'client': 'https://console.cloud.google.com/auth/clients/create',
}


class GoogleError(RuntimeError):
    pass


def _http(url, data=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data is not None else None,
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        detail = e.read(600).decode('utf-8', 'replace')
        try:
            j = json.loads(detail)
            detail = (j.get('error', {}).get('message') if isinstance(j.get('error'), dict) else j.get('error_description') or j.get('error')) or detail
        except ValueError:
            pass
        raise GoogleError(lang.t('Google 返回 {status}：{said}', status=e.code, said=str(detail)[:200])) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise GoogleError(lang.t('连不上 Google：{why}', why=str(e)[:120])) from None


def kind_of(d):
    """Which type of client a client file is: 'installed' (Google's console calls it "Desktop app"), 'web', or ''."""
    return next((k for k in ('installed', 'web') if isinstance(d, dict) and isinstance(d.get(k), dict)), '')


def check_client(client_id, redirect):
    """Ask Google's consent page once for this client, signed in as nobody: '' when Google would show its sign-in
    page, or the reason it shows its error page instead ('redirect_uri_mismatch', 'invalid_client', ...). That reason
    is the first field of the error page's `authError` (12-18: a "Web application" client gives redirect_uri_mismatch
    for 127.0.0.1, a missing one invalid_client, a "Desktop app" one the sign-in page). GoogleError: Google could not
    be reached."""
    url = AUTH + '?' + urllib.parse.urlencode({'client_id': client_id, 'redirect_uri': redirect, 'response_type': 'code',
                                               'scope': ' '.join(BASE)})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=15) as r:
            landed = r.geturl()
    except urllib.error.HTTPError as e:
        landed = e.geturl() or ''
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise GoogleError(lang.t('连不上 Google：{why}', why=str(e)[:120])) from None
    said = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(landed).query)).get('authError')
    if not said and '/oauth/error' not in landed:
        return ''
    try:
        raw = base64.urlsafe_b64decode(said + '=' * (-len(said) % 4))
        reason = raw[2:2 + raw[1]].decode('ascii') if raw[:1] == b'\n' else ''
    except (TypeError, ValueError, IndexError):
        reason = ''
    return reason if re.fullmatch(r'[a-z_]{3,60}', reason or '') else 'error'


def client(folder, team=None, vault=None):
    """{'client_id', 'client_secret', 'kind'} from the plugin's folder or the team's settings, or None."""
    d = Doc(folder, 'google-client.json', vault).read() or (team or {}).get('google_client')
    if not isinstance(d, dict):
        return None
    kind = kind_of(d)
    v = d.get(kind) if kind else d
    if not v.get('client_id') or not v.get('client_secret'):
        return None
    return {'client_id': v['client_id'], 'client_secret': v['client_secret'], 'kind': kind or 'web'}


class Account:
    """The owner's connections, one per service, kept in <plugin folder>/google.json:
    {'gmail': {'refresh_token', 'email', 'at'}, 'calendar': {...}, 'sheets': {...}}. They may be different accounts."""
    def __init__(self, folder, team=None, vault=None):
        self.folder, self.team, self.vault = folder, team, vault
        self.doc = Doc(folder, 'google.json', vault)
        self._access = {}                    # service -> (access token, good until)

    def saved(self):
        d = self.doc.read()
        return {k: v for k, v in d.items() if k in SERVICES and isinstance(v, dict) and v.get('refresh_token')}

    def _keep(self, d):
        self.doc.write(d)

    def status(self):
        """What the settings page shows: is there a client, and for each service whether it is connected and as whom."""
        s, c = self.saved(), client(self.folder, self.team, self.vault)
        return {'client': bool(c), 'kind': (c or {}).get('kind', ''),        # 'web': Google refuses it (CONSOLE)
                'services': {name: {'connected': name in s, 'email': (s.get(name) or {}).get('email', '')} for name in SERVICES}}

    def connected(self, service):
        return service in self.saved()

    def start(self, origin, state, service):
        """The address of Google's consent page for one service. origin: where this monitor's page is open."""
        c = client(self.folder, self.team, self.vault)
        if not c:
            raise GoogleError(lang.t('还没有 Google 的客户端信息'))
        if service not in SERVICES:
            raise GoogleError(lang.t('没有这一项'))
        return AUTH + '?' + urllib.parse.urlencode({
            'client_id': c['client_id'], 'redirect_uri': origin.rstrip('/') + CALLBACK, 'response_type': 'code',
            'access_type': 'offline', 'prompt': 'consent', 'include_granted_scopes': 'false',
            'scope': ' '.join(BASE + SERVICES[service]), 'state': state})

    def finish(self, origin, code, service):
        c = client(self.folder, self.team, self.vault)
        if not c or service not in SERVICES:
            raise GoogleError(lang.t('还没有 Google 的客户端信息'))
        t = _http(TOKEN, {'code': code, 'client_id': c['client_id'], 'client_secret': c['client_secret'],
                          'redirect_uri': origin.rstrip('/') + CALLBACK, 'grant_type': 'authorization_code'})
        if not t.get('refresh_token'):
            raise GoogleError(lang.t('Google 没有给出长期凭据，请再连接一次'))
        email = ''
        try:
            part = t.get('id_token', '').split('.')[1]
            email = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4))).get('email', '')
        except (IndexError, ValueError):
            pass
        d = self.saved()
        d[service] = {'refresh_token': t['refresh_token'], 'email': email, 'scopes': t.get('scope', ''), 'at': time.time()}
        self._keep(d)
        self._access[service] = (t.get('access_token', ''), time.time() + int(t.get('expires_in', 0)) - 60)
        return email

    def forget(self, service):
        d = self.saved()
        if d.pop(service, None) is not None:
            self._keep(d)
        self._access.pop(service, None)

    def token(self, service):
        tok, until = self._access.get(service, ('', 0))
        if tok and time.time() < until:
            return tok
        s, c = self.saved().get(service), client(self.folder, self.team, self.vault)
        if not s or not c:
            raise GoogleError(lang.t('这一项还没有连接'))
        t = _http(TOKEN, {'refresh_token': s['refresh_token'], 'client_id': c['client_id'],
                          'client_secret': c['client_secret'], 'grant_type': 'refresh_token'})
        self._access[service] = (t['access_token'], time.time() + int(t.get('expires_in', 0)) - 60)
        return t['access_token']

    def of(self, service):
        """The connection of one service, for the reading functions below."""
        return Service(self, service)


class Service:
    def __init__(self, account, name):
        self.account, self.name = account, name

    def get(self, url, params=None):
        return _http(url + ('?' + urllib.parse.urlencode(params, doseq=True) if params else ''),
                     headers={'Authorization': 'Bearer ' + self.account.token(self.name)})


# ---- what can be read ----
def _iso(ts):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(ts))


def gmail_search(acct, query, days=30, limit=8):
    """Mails matching Gmail's own search words within the last days: subject, from, date, a snippet and an id."""
    q = ('%s newer_than:%dd' % (query or '', max(1, int(days)))).strip()
    ids = [m['id'] for m in acct.get('https://gmail.googleapis.com/gmail/v1/users/me/messages',
                                     {'q': q, 'maxResults': limit}).get('messages', [])]
    out = []
    for mid in ids:
        m = acct.get('https://gmail.googleapis.com/gmail/v1/users/me/messages/' + mid,
                     {'format': 'metadata', 'metadataHeaders': ['Subject', 'From', 'Date']})
        h = {x['name']: x['value'] for x in (m.get('payload') or {}).get('headers', [])}
        out.append({'id': mid, 'subject': h.get('Subject', ''), 'from': h.get('From', ''), 'date': h.get('Date', ''),
                    'snippet': m.get('snippet', '')})
    return out


def _mail_text(part):
    if part.get('mimeType') == 'text/plain' and (part.get('body') or {}).get('data'):
        d = part['body']['data']
        return base64.urlsafe_b64decode(d + '=' * (-len(d) % 4)).decode('utf-8', 'replace')
    return '\n'.join(filter(None, (_mail_text(p) for p in part.get('parts', []))))


def gmail_read(acct, mid, limit=6000):
    m = acct.get('https://gmail.googleapis.com/gmail/v1/users/me/messages/' + urllib.parse.quote(mid), {'format': 'full'})
    h = {x['name']: x['value'] for x in (m.get('payload') or {}).get('headers', [])}
    text = _mail_text(m.get('payload') or {}) or m.get('snippet', '')
    return {'subject': h.get('Subject', ''), 'from': h.get('From', ''), 'to': h.get('To', ''), 'date': h.get('Date', ''),
            'text': re.sub(r'\n{3,}', '\n\n', text)[:limit]}


def calendar_events(acct, start, end, query='', limit=40):
    """Events of the owner's main calendar between two moments (seconds), in order."""
    params = {'timeMin': _iso(start), 'timeMax': _iso(end), 'singleEvents': 'true', 'orderBy': 'startTime', 'maxResults': limit}
    if query:
        params['q'] = query
    out = []
    for e in acct.get('https://www.googleapis.com/calendar/v3/calendars/primary/events', params).get('items', []):
        out.append({'title': e.get('summary', '（没有标题）'),       # zh-only: for the agent
                    'start': (e.get('start') or {}).get('dateTime') or (e.get('start') or {}).get('date', ''),
                    'end': (e.get('end') or {}).get('dateTime') or (e.get('end') or {}).get('date', ''),
                    'where': e.get('location', ''), 'link': e.get('htmlLink', ''),
                    'people': [a.get('displayName') or a.get('email', '') for a in e.get('attendees', [])][:20]})
    return out


def sheet_id(text):
    m = re.search(r'/spreadsheets/d/([\w-]{20,})', text or '')
    return m.group(1) if m else (text or '').strip()


def sheets_find(acct, name, limit=10):
    """Spreadsheets whose name contains these words, newest first."""
    q = "mimeType='application/vnd.google-apps.spreadsheet' and trashed=false and name contains '%s'" % name.replace("'", "\\'")
    files = acct.get('https://www.googleapis.com/drive/v3/files', {
        'q': q, 'pageSize': limit, 'orderBy': 'modifiedTime desc', 'fields': 'files(id,name,modifiedTime,webViewLink)',
        'supportsAllDrives': 'true', 'includeItemsFromAllDrives': 'true'}).get('files', [])
    return [{'id': f['id'], 'name': f.get('name', ''), 'modified': f.get('modifiedTime', ''), 'link': f.get('webViewLink', '')} for f in files]


def sheets_changed(acct, start, end, limit=100):
    """Spreadsheets changed since start, as Google Drive says (only those this person can open): (mine, others).
    mine: the ones this person last changed between start and end (Drive's modifiedByMeTime: when *they* last changed
    it; someone who changed one again after `end` shows that later time, and it is not counted). others: changed by
    someone else in that time, newest first."""
    q = "mimeType='application/vnd.google-apps.spreadsheet' and trashed=false and modifiedTime > '%s'" % _iso(start)
    files = acct.get('https://www.googleapis.com/drive/v3/files', {
        'q': q, 'pageSize': limit, 'orderBy': 'modifiedTime desc', 'supportsAllDrives': 'true', 'includeItemsFromAllDrives': 'true',
        'fields': 'files(id,name,modifiedTime,modifiedByMeTime,webViewLink,lastModifyingUser(displayName,emailAddress,me))'}).get('files', [])
    mine, others = [], []
    for f in files:
        row = {'name': f.get('name', ''), 'link': f.get('webViewLink', ''), 'modified': f.get('modifiedTime', ''),
               'by': (f.get('lastModifyingUser') or {}).get('displayName') or (f.get('lastModifyingUser') or {}).get('emailAddress', ''),
               'mine_at': f.get('modifiedByMeTime', '')}
        if row['mine_at'] and _iso(start) <= row['mine_at'][:19] + 'Z' <= _iso(end):
            mine.append(row)
        elif row['modified'][:19] + 'Z' <= _iso(end):
            others.append(row)
    return mine, others


def sheets_read(acct, sheet, rng='', rows=60):
    """The tabs of a spreadsheet and the values of a range (the top of the first tab when no range is given)."""
    sid = sheet_id(sheet)
    base = 'https://sheets.googleapis.com/v4/spreadsheets/' + urllib.parse.quote(sid)
    meta = acct.get(base, {'fields': 'properties.title,sheets.properties(title,gridProperties(rowCount,columnCount))'})
    tabs = [s['properties'] for s in meta.get('sheets', [])]
    if not rng and tabs:
        rng = "'%s'!A1:Z%d" % (tabs[0]['title'].replace("'", "''"), rows)
    values = acct.get(base + '/values/' + urllib.parse.quote(rng, safe=''), {'majorDimension': 'ROWS'}).get('values', []) if rng else []
    return {'title': (meta.get('properties') or {}).get('title', ''),
            'link': 'https://docs.google.com/spreadsheets/d/%s' % sid,
            'tabs': [{'title': t.get('title', ''), 'rows': (t.get('gridProperties') or {}).get('rowCount'),
                      'columns': (t.get('gridProperties') or {}).get('columnCount')} for t in tabs],
            'range': rng, 'values': values[:400]}
