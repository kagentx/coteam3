"""Systems its owner adds for their agent to read (a company's Confluence, Jira, GitLab, or any site with an API and a
token): "添加其他系统" on the settings page.

The agent never gets the token. It asks for a path under the site's address; this program sends one GET request
there with the token, and gives the agent what came back. Nothing but GET is ever sent, nothing goes to another
address, and a redirect to another site is not followed. So the promise of the page holds here too: the agent reads,
and cannot change anything.

    config.json  'sites': [{'id', 'kind', 'name', 'url', 'auth', 'user', 'header', 'check', 'how', 'at', 'account'}]
    the token    keychain.Doc(folder, 'site-<id>.json', vault) -> {'token': '...'}: one keychain item per site on a Mac

What the presets say about where a token is found and which paths to read was written from what these systems
document; it was not tried with an account of every kind."""
import base64
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from . import lang
from .keychain import Doc

KIND = 'sites'          # the kind the team's rules know them by: one switch for all of them
PREFIX = 'site:'        # the name of one of them among the sources
TOOL = 'read_site_'     # the name of the agent's tool for one of them
MAX = 2 * 1024 * 1024   # bytes read of one answer
AUTH = ('bearer', 'basic', 'header')

# what one can add without knowing its API: for each, where its token is made and how the agent reads it. Said in its
# owner's language where they are handed out (preset, presets)
PRESETS = {
    'confluence': {
        'label': 'Confluence', 'ab': 'Co', 'what': lang.N_('Atlassian 的文档和知识库'), 'name': lang.N_('公司 Confluence'), 'url': 'https://confluence.example.com',
        'token': lang.N_('个人访问令牌'), 'where': lang.N_('在 Confluence 右上角点头像 →「设置」→「个人访问令牌」，新建一个，复制过来。'),
        'where_url': '{base}/plugins/personalaccesstokens/usertokens.action', 'check': '/rest/api/user/current',
        'how': lang.N_('搜索：/rest/api/content/search?cql=text~"关键词"&limit=10\n读一页：/rest/api/content/页面编号?expand=body.storage')},
    'jira': {
        'label': 'Jira', 'ab': 'Ji', 'what': lang.N_('任务、需求和缺陷'), 'name': lang.N_('公司 Jira'), 'url': 'https://jira.example.com',
        'token': lang.N_('个人访问令牌'), 'where': lang.N_('在 Jira 右上角点头像 →「个人资料」→「个人访问令牌」，新建一个，复制过来。'),
        'where_url': '{base}/secure/ViewProfile.jspa', 'check': '/rest/api/2/myself',
        'how': lang.N_('搜索：/rest/api/2/search?jql=text~"关键词"&maxResults=10\n读一条：/rest/api/2/issue/编号')},
    'gitlab': {
        'label': 'GitLab', 'ab': 'GL', 'what': lang.N_('代码、合并请求和问题'), 'name': lang.N_('公司 GitLab'), 'url': 'https://gitlab.example.com',
        'token': lang.N_('个人访问令牌（只勾 read_api）'), 'where': lang.N_('在 GitLab 点头像 →「偏好设置」→「访问令牌」，新建一个，权限只勾 read_api。'),
        'where_url': '{base}/-/user_settings/personal_access_tokens', 'check': '/api/v4/user',
        'how': lang.N_('搜索问题：/api/v4/search?scope=issues&search=关键词\n读一个合并请求：/api/v4/projects/项目编号/merge_requests/编号')},
    'github': {
        'label': 'GitHub', 'ab': 'GH', 'what': lang.N_('代码、拉取请求和问题'), 'name': 'GitHub', 'url': 'https://api.github.com',
        'token': lang.N_('细粒度个人访问令牌（只读）'), 'where': lang.N_('在 GitHub 的 Settings → Developer settings → Fine-grained tokens 新建一个，只给读取权限。'),
        'where_url': 'https://github.com/settings/personal-access-tokens', 'check': '/user',
        'how': lang.N_('搜索问题：/search/issues?q=关键词+org:你们的组织\n读一个问题：/repos/组织/仓库/issues/编号')},
    'other': {
        'label': lang.N_('其他网站'), 'ab': '', 'what': lang.N_('有接口、能用令牌读的系统'), 'name': '', 'url': '', 'token': lang.N_('令牌'), 'where': '',
        'where_url': '', 'check': '', 'how': ''},
}
CLOUD = {           # Atlassian's own cloud (….atlassian.net): an e-mail address and an API token, by Basic
    'token': lang.N_('API 令牌'), 'where': lang.N_('在 id.atlassian.com 的「安全」→「API 令牌」里新建一个，复制过来。'),
    'where_url': 'https://id.atlassian.com/manage-profile/security/api-tokens'}


class SiteError(RuntimeError):
    """What went wrong, said for a person; status: what the site answered (401, 403, …), 0 when it did not."""
    def __init__(self, text, status=0):
        super().__init__(text)
        self.status = status


SAID = ('label', 'what', 'name', 'token', 'where', 'how')


def _said(p):
    """A preset with its words in its owner's language."""
    return dict(p, **{k: lang.t(p[k]) for k in SAID if isinstance(p.get(k), str) and p[k]})


def cloud(kind, url):
    return kind in ('confluence', 'jira') and urllib.parse.urlsplit(url or '').hostname is not None and \
        urllib.parse.urlsplit(url).hostname.endswith('.atlassian.net')


def preset(kind, url=''):
    """The preset of a kind, as it is for this address (Atlassian's cloud asks for another token)."""
    p = dict(PRESETS.get(kind) or PRESETS['other'])
    if cloud(kind, url):
        p.update(CLOUD)
    return _said(p)


def presets():
    """For the page: [{'kind', 'label', 'ab', 'what', 'name', 'url', 'token', 'where', 'where_url', 'how', 'cloud': {...}}]."""
    return [dict(_said(p), kind=k, cloud=_said(CLOUD) if k in ('confluence', 'jira') else None) for k, p in PRESETS.items()]


def base(kind, url):
    """The address its paths are under: what its owner typed, tidied. Raises SiteError for what is not an address."""
    url = (url or '').strip().rstrip('/')
    if url and '://' not in url:
        url = 'https://' + url
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ('https', 'http') or not parts.hostname or parts.username or parts.password:
        raise SiteError(lang.t('网址要写成 https://… 的样子'))
    if parts.query or parts.fragment:
        raise SiteError(lang.t('网址只写到站点为止，不要带 ? 或 # 后面的部分'))
    if kind == 'github' and parts.hostname == 'github.com':
        return 'https://api.github.com'
    if kind == 'confluence' and cloud(kind, url) and not parts.path.startswith('/wiki'):
        return url + '/wiki'
    return url


def origin(url):
    p = urllib.parse.urlsplit(url)
    return (p.scheme, (p.hostname or '').lower(), p.port or (443 if p.scheme == 'https' else 80))


def target(site, path):
    """The address one read goes to: a path under the site, or a whole address of the same site. Anything else raises."""
    path = (path or '').strip()
    if not path:
        raise SiteError(lang.t('要给一个路径，例如 /api/search?q=关键词'))
    if re.match(r'^[a-z][a-z0-9+.-]*://', path, re.I):
        url = path
    else:
        url = site['url'].rstrip('/') + '/' + path.lstrip('/')
    if origin(url) != origin(site['url']):
        raise SiteError(lang.t('只能读 {host} 上的内容', host=urllib.parse.urlsplit(site['url']).netloc))
    if any(c in url for c in '\r\n'):
        raise SiteError(lang.t('路径里不能有换行'))
    # what the agent wrote as it reads (spaces, Chinese, quotes) is encoded; what is encoded already stays as it is
    return urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")


def headers(site, token):
    auth = site.get('auth') or 'bearer'
    h = {'Accept': 'application/json, text/plain;q=0.9, text/html;q=0.8, */*;q=0.5', 'User-Agent': 'CoTeam3'}
    if auth == 'basic':
        h['Authorization'] = 'Basic ' + base64.b64encode(('%s:%s' % (site.get('user', ''), token)).encode()).decode()
    elif auth == 'header':
        h[site.get('header') or 'Authorization'] = token
    else:
        h['Authorization'] = 'Bearer ' + token
    return h


class _Stay(urllib.request.HTTPRedirectHandler):
    """Follows a redirect within the site (with the token), and refuses one to anywhere else (where the token would go)."""
    def __init__(self, home):
        self.home = home

    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        if origin(newurl) != self.home:
            raise SiteError(lang.t('对方把请求转到了别的网站（{host}），没有跟过去', host=urllib.parse.urlsplit(newurl).netloc))
        new = super().redirect_request(req, fp, code, msg, hdrs, newurl)
        if new is not None and new.get_method() != 'GET':
            raise SiteError(lang.t('对方要求改用别的请求方式，没有照做'))
        return new


def get(site, token, path, timeout=20, opener=None):
    """One GET under the site -> (status, content type, text). Raises SiteError with what went wrong, said for a person."""
    url = target(site, path)
    req = urllib.request.Request(url, headers=headers(site, token), method='GET')
    open_ = opener or urllib.request.build_opener(_Stay(origin(site['url']))).open
    try:
        with open_(req, timeout=timeout) as r:
            body = r.read(MAX + 1)
            kind = r.headers.get('Content-Type', '') if r.headers else ''
            return getattr(r, 'status', 200), kind, _text(body[:MAX], kind) + ('\n…（太长，后面的没有读）' if len(body) > MAX else '')     # zh-only: for the agent
    except urllib.error.HTTPError as e:
        said = _text(e.read(600) or b'', e.headers.get('Content-Type', '') if e.headers else '')
        e.close()
        host, why = urllib.parse.urlsplit(url).netloc, ('%d %s' % (e.code, e.reason or '')).strip()
        raise SiteError(lang.t('{host} 回答「{why}」：{said}', host=host, why=why, said=said.strip()[:200]) if said.strip() else
                        lang.t('{host} 回答「{why}」', host=host, why=why), e.code) from None
    except SiteError:
        raise
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise SiteError(lang.t('连不上 {host}：{why}', host=urllib.parse.urlsplit(url).netloc, why=str(getattr(e, 'reason', e))[:120])) from None


def _text(body, kind):
    """What came back, as text the agent can read: JSON compacted, a page without its tags."""
    text = body.decode('utf-8', 'replace')
    if 'json' in kind or text[:1] in '{[':
        try:
            return json.dumps(json.loads(text), ensure_ascii=False, separators=(',', ':'))
        except ValueError:
            pass
    if 'html' in kind or re.match(r'\s*<(!doctype|html)', text, re.I):
        text = re.sub(r'(?is)<(script|style|head)\b.*?</\1>', ' ', text)
        text = re.sub(r'(?s)<br\s*/?>|</(p|div|li|h[1-6]|tr)>', '\n', text)
        text = html.unescape(re.sub(r'(?s)<[^>]+>', ' ', text))
        text = re.sub(r'[ \t\f\v]+', ' ', text)
        text = re.sub(r'\n\s*\n+', '\n\n', text).strip()
    return text


def account(text):
    """Whose token it is, when the check's answer says so (the presets' check addresses answer with the user)."""
    try:
        d = json.loads(text)
    except ValueError:
        return ''
    if isinstance(d, dict):
        for k in ('username', 'login', 'name', 'displayName', 'emailAddress', 'email'):
            if isinstance(d.get(k), str) and d[k].strip():
                return d[k].strip()[:80]
    return ''


def check(site, token, opener=None):
    """Read the check address once with the token -> whose it is ('' when it does not say). Raises SiteError."""
    _, _, text = get(site, token, site.get('check') or '/', opener=opener)
    return account(text)


def tidy(b, old=None):
    """What the page sent for one site, checked and put in the shape it is kept in (without the token). Raises SiteError."""
    old = old or {}
    kind = str(b.get('kind') or old.get('kind') or 'other')
    if kind not in PRESETS:
        raise SiteError(lang.t('没有这一种'))
    p = preset(kind, str(b.get('url', old.get('url', ''))))
    name = re.sub(r'\s+', ' ', str(b.get('name', old.get('name', '')) or p['name'])).strip()[:40]
    if not name:
        raise SiteError(lang.t('要给它起个名字'))
    url = base(kind, str(b.get('url', old.get('url', ''))))
    auth = 'basic' if cloud(kind, url) else str(b.get('auth') or old.get('auth') or 'bearer') if kind == 'other' else 'bearer'
    if auth not in AUTH:
        raise SiteError(lang.t('不认识这种带令牌的方式'))
    user = str(b.get('user', old.get('user', '')) or '').strip()[:120]
    if auth == 'basic' and not user:
        raise SiteError(lang.t('要填登录 Atlassian 用的邮箱') if kind != 'other' else lang.t('要填用户名'))
    header = str(b.get('header', old.get('header', '')) or '').strip()[:60]
    if auth == 'header' and not re.match(r'^[A-Za-z0-9-]+$', header):
        raise SiteError(lang.t('请求头的名字只能有字母、数字和短横线'))
    check_at = str(b.get('check', old.get('check', '')) or p['check'] or '/').strip()[:300]
    how = str(b.get('how', old.get('how', '')) or p['how']).strip()[:1500]
    return {'kind': kind, 'name': name, 'url': url, 'auth': auth, 'user': user if auth == 'basic' else '',
            'header': header if auth == 'header' else '', 'check': check_at, 'how': how}


def token_of(folder, sid, vault=None):
    return str(Doc(folder, 'site-%s.json' % sid, vault).read().get('token') or '')


def keep_token(folder, sid, token, vault=None):
    Doc(folder, 'site-%s.json' % sid, vault).write({'token': token} if token else {})


def shown(site):
    """The address as the page shows it: without https:// and the end slash."""
    return re.sub(r'^https?://', '', site.get('url', '')).rstrip('/')
