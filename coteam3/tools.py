"""The read-only tools every assistant gets, and nothing else: the same for Claude, Codex and Cursor.

A source its owner switched off, or that is not connected on this computer, has no tool at all, so what an agent can
look in is exactly what the settings page shows. Every function here only reads."""
import datetime as dt
import glob
import json
import os
import re
import time

from . import connections, google, keychain, lang, notion_mcp, readers

# what each is called: said in its owner's language where it is shown (Reader.sources), and to teammates as it is
# here, so that each one's page says it in theirs
SOURCES = (('claude', lang.N_('Claude Code 的会话和记忆')), ('codex', lang.N_('Codex 的会话和记忆')), ('cursor', lang.N_('Cursor 的会话')),
           ('localdocs', lang.N_('本机文件夹')), ('notion', 'Notion'), ('gmail', lang.N_('Gmail 邮件')),
           ('calendar', lang.N_('Google 日历')), ('sheets', lang.N_('Google 表格')))
OPT_IN = ()             # a source that is off until its owner switches it on, even when it can be read (none now)
NAMES = tuple(n for n, _ in SOURCES)
# what the team's rules can forbid: each kind above, and the systems members added themselves, as one kind
RULES = NAMES + (connections.KIND,)
LOCAL = {'claude': readers.ClaudeSessions, 'codex': readers.CodexSessions, 'cursor': readers.CursorSessions}
MEMORY = {'claude': ('.claude', 'projects', '*', 'memory', '*.md'), 'codex': ('.codex', 'memories', '**', '*.md')}
LIMIT = 14000           # characters one call may return


def _json(path):
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _day(text, end=False):
    """Seconds for 'YYYY-MM-DD' in local time (the end of that day when end)."""
    d = dt.datetime.strptime(text.strip()[:10], '%Y-%m-%d')
    return (d + dt.timedelta(days=1) if end else d).timestamp()


def _hm(t):
    return time.strftime('%m-%d %H:%M', time.localtime(t))


def _words(query):
    return [w for w in re.split(r'[\s,，、]+', query or '') if w]        # zh-only: the marks a query is split at


class Reader:
    """What can be read on this computer, as its owner set it. folder: the plugin's own folder."""
    def __init__(self, folder, home=None, state_root=None, every=False, only=None, vault=None):
        self.folder, self.every = folder, every       # every: all that can be read, whatever the switches (research)
        # only: the names of the tools this run may use. The others are neither listed nor run, so it holds for every
        # assistant: Claude Code can be given a list of tools, Codex and Cursor cannot
        self.only = frozenset(only) if only is not None else None
        self.home = home or os.path.expanduser('~')
        self.state_root = state_root or os.path.dirname(os.path.dirname(folder))
        self.cfg = _json(os.path.join(folder, 'config.json'))
        self.switches = _json(os.path.join(folder, 'local.json')).get('reads') or {}
        # what the team's admins do not allow any agent to look in (the team's rules, kept here by app._look)
        self.banned = frozenset(_json(os.path.join(folder, 'rules.json')).get('banned_kinds') or [])
        # what the team shares, opened for this computer (app._team); vault: where secrets are kept (keychain.Doc)
        self.team = keychain.Doc(folder, 'team.json', vault).read()
        self.google = google.Account(folder, self.team, vault)
        self.vault = vault
        self.notion = notion_mcp.Own(folder, vault)          # its owner's own Notion connection (an account or a token)
        # the systems its owner added (connections.py), by id; their tokens are read when first needed
        self.sites = {x['id']: x for x in self.cfg.get('sites') or [] if isinstance(x, dict) and x.get('id') and x.get('url')}
        self._tokens = {}
        # own: where the agent's own sessions run (sessions.Kept): what it was told there is not one of the materials
        self.env = {'home': self.home, 'state_root': self.state_root, 'config': self.cfg, 'team': self.team,
                    'own': os.path.join(folder, 'sessions'), 'notion_own': self.notion}

    def on(self, name):
        """Is the switch on. The plugin sets every source's switch the first time it sees the source (source._settle:
        off when it cannot be read then); a source nobody has set yet counts as on, and is still only used when it can
        be read."""
        return not self.forbidden(name) and (self.every or bool(self.switches.get(name, True)))

    def forbidden(self, name):
        """Do the team's rules forbid it (one of the systems a member added: when they forbid those)."""
        return (connections.KIND if name.startswith(connections.PREFIX) else name) in self.banned

    # ---- the systems its owner added ----
    def site(self, name):
        """The site a source's name or a tool's name stands for, or None."""
        sid = name[len(connections.PREFIX):] if name.startswith(connections.PREFIX) else name[len(connections.TOOL):] if name.startswith(connections.TOOL) else ''
        return self.sites.get(sid)

    def site_secret(self, sid):
        """{'token', 'broken': when it was last refused, if it was} as kept for one site."""
        if sid not in self._tokens:
            self._tokens[sid] = keychain.Doc(self.folder, 'site-%s.json' % sid, self.vault).read()
        return self._tokens[sid]

    def ready(self, name, live=False):
        """(usable on this computer, what is still missing). A source that is not usable cannot be switched on: its
        switch is grey on the settings page and says what is missing. live: the check made at the moment its owner
        switches it on, which for an authorization also asks the service whether it still holds."""
        if self.forbidden(name):
            return False, lang.t('团队规则不允许')
        if name.startswith(connections.PREFIX):
            site = self.site(name)
            kept = self.site_secret(site['id']) if site else {}
            if not kept.get('token'):
                return False, lang.t('还没填令牌')
            if kept.get('broken'):
                return False, lang.t('令牌 {day} 起不能用了，Agent 现在查不到这一类', day=lang.day(kept['broken']))
            return True, ''
        if name in LOCAL:
            return LOCAL[name](self.env).ready()
        if name == 'notion':
            return readers.Notion(self.env).ready()
        if name == 'localdocs':
            return readers.LocalDocs(self.env).ready()
        g = self.google.status()
        if not g['client']:
            return False, lang.t('要管理员先在「团队」的「共用的连接」里设置好 Google 的连接')
        return (True, '') if g['services'][name]['connected'] else (False, lang.t('还没连接'))

    def detail(self, name):
        """Whose account a usable source reads with, for the settings page."""
        if name in google.SERVICES:
            return self.google.status()['services'][name].get('email', '')
        if name == 'localdocs':
            return ('、' if lang.now() == 'zh' else ', ').join(readers.LocalDocs(self.env).roots())
        if name == 'notion':
            way = readers.Notion(self.env).found()[2]
            if way == 'oauth':
                ws = self.notion.read().get('workspace')
                return lang.t('用 Notion 账号授权（{ws} 的工作区）', ws=ws) if ws else lang.t('用 Notion 账号授权##连接方式')
            return {'own': lang.t('用你自己的密钥'), 'team': lang.t('用团队共用的密钥（管理员放的）')}.get(way, '')
        if name.startswith(connections.PREFIX) and self.site(name):
            return lang.t('你添加的 · {site}', site=connections.shown(self.site(name)))
        return ''

    def sources(self):
        """[{'name', 'label', 'named', 'on', 'ok', 'hint', 'detail'}] for the settings page and for teammates. label: in
        its owner's language; named: as SOURCES has it, which is what teammates are told (each one's core says it in
        theirs). What its owner named a system they added is said as they wrote it."""
        out = []
        for name, label in SOURCES + tuple((connections.PREFIX + x['id'], x.get('name') or x['url']) for x in self.sites.values()):
            ok, hint = self.ready(name)
            s = {'name': name, 'label': lang.t(label) if name in NAMES else label, 'named': label, 'on': self.on(name), 'ok': ok, 'hint': '' if ok else hint, 'banned': self.forbidden(name),
                 'detail': self.detail(name) if ok else ''}
            site = self.site(name)
            if site:            # what the page shows when the line is unfolded; never the token
                s['site'] = {k: site.get(k, '') for k in ('id', 'kind', 'auth', 'user', 'header', 'check', 'how', 'account', 'at')}
                s['site']['url'], s['site']['shown'] = site['url'], connections.shown(site)
                s['site']['broken'] = bool(self.site_secret(site['id']).get('broken'))
            out.append(s)
        return out

    def labels(self, names):
        """What the sources of these names are called, in the order of the page."""
        return [s['label'] for s in self.sources() if s['name'] in names]

    def usable(self):
        return [s['name'] for s in self.sources() if s['on'] and s['ok']]

    # ---- the tools ----
    def tools(self):
        """The tool definitions for the sources that are on and usable."""
        use, out = self.usable(), []
        prop = lambda **kw: {'type': 'object', 'properties': kw, 'required': [k for k, v in kw.items() if v.pop('must', False)]}
        text = lambda d, must=False: {'type': 'string', 'description': d, 'must': must}
        local = [n for n in use if n in LOCAL]
        # zh-only{: what the agent is told of its tools
        if local:
            out.append({'name': 'search_sessions', 'description': '在主人和助手的会话记录、助手的长期记忆里找（%s）。返回命中的片段。' % '、'.join(local),
                        'inputSchema': prop(query=text('关键词，空格分隔；用资料原文里会出现的写法', True),
                                            days={'type': 'integer', 'description': '往回查多少天，默认 30'})})
        if 'localdocs' in use:
            out.append({'name': 'search_local_docs', 'description': '在主人指定的本机文件夹（%s）的文本文件里按关键词找，返回路径和命中的片段。' % '、'.join(os.path.basename(r) for r in readers.LocalDocs(self.env).roots()),
                        'inputSchema': prop(query=text('关键词，空格分隔', True), days={'type': 'integer', 'description': '只找这么多天内改过的，默认 365'})})
            out.append({'name': 'read_local_doc', 'description': '读主人指定的本机文件夹里的一个文本文件。路径用 search_local_docs 给的写法。',
                        'inputSchema': prop(path=text('文件路径', True))})
        if 'notion' in use:
            out.append({'name': 'search_notion', 'description': '查 Notion 页面：按关键词，或按最后编辑时间（可以两个都给）。返回标题、链接、最后编辑时间。',
                        'inputSchema': prop(query=text('关键词；只按时间查时留空'), edited_after=text('只要这一天及之后编辑过的，YYYY-MM-DD'),
                                            edited_before=text('只要这一天及之前编辑过的，YYYY-MM-DD'))})
            out.append({'name': 'read_notion', 'description': '读一个 Notion 页面的正文。', 'inputSchema': prop(page=text('页面链接或编号', True))})
        if 'gmail' in use:
            out.append({'name': 'search_mail', 'description': '查主人的 Gmail。query 用 Gmail 自己的搜索写法（关键词、from:、subject: 等）。返回主题、发件人、日期、摘要和编号。',
                        'inputSchema': prop(query=text('搜索词', True), days={'type': 'integer', 'description': '往回查多少天，默认 30'})})
            out.append({'name': 'read_mail', 'description': '读一封邮件的正文。', 'inputSchema': prop(id=text('search_mail 返回的编号', True))})
        if 'calendar' in use:
            out.append({'name': 'list_events', 'description': '列出主人日历上一段时间里的日程：标题、起止时间、地点、参加的人。',
                        'inputSchema': prop(start=text('开始日期，YYYY-MM-DD', True), end=text('结束日期（含），YYYY-MM-DD', True), query=text('只要标题或内容里有这个词的'))})
        if 'sheets' in use:
            out.append({'name': 'find_sheet', 'description': '按名字找 Google 表格。返回名字、链接、最后修改时间。', 'inputSchema': prop(name=text('表格名字里的词', True))})
            out.append({'name': 'read_sheet', 'description': '读一张 Google 表格：有哪些分页，以及某个范围的内容（不给范围就读第一个分页的开头）。',
                        'inputSchema': prop(sheet=text('表格链接或编号', True), range=text("范围，例如 '分页名'!A1:H80"))})
        for name in [n for n in use if n.startswith(connections.PREFIX)]:
            site = self.site(name)
            how = (site.get('how') or '').strip()
            out.append({'name': connections.TOOL + site['id'],
                        'description': '从「%s」（%s）读内容：给这个网址下的一个路径（或这个网站的完整链接），用主人的令牌发一个只读请求，返回对方的回答。'
                                       '只能读这个网站，不能改任何东西。%s' % (site.get('name', ''), connections.shown(site), ('怎么查：\n' + how) if how else ''),
                        'inputSchema': prop(path=text('路径，例如 /api/search?q=关键词；也可以是这个网站的完整链接', True))})
        # }zh-only
        if self.only is not None:                   # a run that may use these alone: the rest are not there
            out = [t for t in out if t['name'] in self.only]
        return out

    # zh-only{: what the tools give the agent
    def call(self, name, args):
        """Run one tool and return text. Raises ValueError for a tool that is not offered."""
        if name not in {t['name'] for t in self.tools()}:
            raise ValueError('没有这个工具，或者主人关掉了这类资料：' + name)
        out = self._read_site(self.site(name), args or {}) if name.startswith(connections.TOOL) else getattr(self, '_' + name)(args or {})
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=1)
        return text if len(text) <= LIMIT else text[:LIMIT] + '\n…（太长，后面的没有给出；请缩小范围再查）'

    def _since(self, a, default=30):
        try:
            days = int(a.get('days') or default)
        except (TypeError, ValueError):
            days = default
        return time.time() - max(1, min(days, 400)) * 86400

    def _search_sessions(self, a):
        kws, since, hits = _words(a.get('query')), self._since(a), []
        if not kws:
            return '要给关键词'
        for name in [n for n in self.usable() if n in LOCAL]:
            hits += LOCAL[name](self.env).search(kws, since, 8)
            if name in MEMORY:
                for path in glob.glob(os.path.join(self.home, *MEMORY[name]), recursive=True):
                    try:
                        with open(path, encoding='utf-8', errors='replace') as f:
                            body = f.read(200000)
                    except OSError:
                        continue
                    if readers.score(body, kws):
                        hits.append({'label': '%s 的记忆' % name.capitalize(), 'title': os.path.basename(path),
                                     'when': os.path.getmtime(path), 'text': readers.excerpt(body, kws, 400)})
        return [{'来源': h['label'], '标题': h['title'], '时间': time.strftime('%Y-%m-%d %H:%M', time.localtime(h['when'])) if h.get('when') else '',
                 '片段': h['text']} for h in hits[:24]] or '没有找到'

    def _search_local_docs(self, a):
        kws = _words(a.get('query'))
        if not kws:
            return '要给关键词'
        hits = readers.LocalDocs(self.env).search(kws, self._since(a, 365), 10)
        return [{'路径': h['title'], '修改时间': _hm(h['when']), '片段': h['text']} for h in hits] or '没有找到'

    def _read_local_doc(self, a):
        d = readers.LocalDocs(self.env)
        path = d.resolve(a.get('path'))
        if not path:
            return '读不了：只能读本地知识库目录里的文本文件，路径用 list_local_docs 给的写法'
        text = d.read(path)
        return '%s\n\n%s' % (d.shown(path), text[:12000] + ('\n…（太长，后面的没有给出）' if len(text) > 12000 else ''))

    def _read_site(self, site, a):
        """One GET under the site. A token the site refuses is marked, so the settings page says it does not work."""
        kept = self.site_secret(site['id'])
        try:
            _, _, text = connections.get(site, kept.get('token', ''), str(a.get('path', '')))
        except connections.SiteError as e:
            if e.status in (401, 403) and not kept.get('broken'):
                keychain.Doc(self.folder, 'site-%s.json' % site['id'], self.vault).write(dict(kept, broken=time.time()))
                self._tokens.pop(site['id'], None)
            raise
        return text or '对方回答是空的'

    def _notion_session(self):
        if getattr(self, '_mcp', None) is None:
            self._mcp = notion_mcp.Session(self.notion)
        return self._mcp

    def _search_notion(self, a):
        n = readers.Notion(self.env)
        if n.found()[2] == 'oauth':        # with its owner's account: through Notion's MCP server
            return self._notion_session().search(a.get('query', ''), (a.get('edited_after') or '')[:10], (a.get('edited_before') or '')[:10]) or '没有找到'
        after = _day(a['edited_after']) if a.get('edited_after') else 0
        before = _day(a['edited_before'], True) if a.get('edited_before') else float('inf')
        out, cursor = [], None
        for _ in range(4):
            body = {'page_size': 50, 'filter': {'property': 'object', 'value': 'page'},
                    'sort': {'direction': 'descending', 'timestamp': 'last_edited_time'}}
            if a.get('query'):
                body['query'] = a['query']
            if cursor:
                body['start_cursor'] = cursor
            res = n.call('search', body)
            stop = False
            for p in res.get('results', []):
                when = readers._stamp({'timestamp': p.get('last_edited_time')})
                if when < after:
                    stop = True
                    break
                if when < before:
                    title = ''.join(t.get('plain_text', '') for prop in (p.get('properties') or {}).values()
                                    if prop.get('type') == 'title' for t in prop.get('title', []))
                    out.append({'标题': title or '未命名', '链接': p.get('url', ''),
                                '最后编辑': time.strftime('%Y-%m-%d %H:%M', time.localtime(when))})
            cursor = res.get('next_cursor')
            if stop or not cursor or len(out) >= 60:
                break
        return out[:60] or '没有找到'

    def _read_notion(self, a):
        m = re.search(r'([0-9a-f]{32})(?:[?#]|$)', re.sub(r'-', '', a.get('page', '')))
        if readers.Notion(self.env).found()[2] == 'oauth':
            return self._notion_session().fetch(a.get('page', '')) or '这个页面没有读到正文'
        if not m:
            return '看不出是哪个页面'
        n, lines, cursor = readers.Notion(self.env), [], None
        for _ in range(3):
            res = n.call('blocks/%s/children?page_size=100%s' % (m.group(1), '&start_cursor=' + cursor if cursor else ''))
            for b in res.get('results', []):
                line = ''.join(t.get('plain_text', '') for t in (b.get(b.get('type'), {}) or {}).get('rich_text', []))
                if line:
                    lines.append(line)
            cursor = res.get('next_cursor')
            if not cursor:
                break
        return '\n'.join(lines) or '这个页面没有读到正文'

    def _search_mail(self, a):
        return google.gmail_search(self.google.of('gmail'), a.get('query', ''), (time.time() - self._since(a)) / 86400) or '没有找到'

    def _read_mail(self, a):
        return google.gmail_read(self.google.of('gmail'), a.get('id', ''))

    def _list_events(self, a):
        return google.calendar_events(self.google.of('calendar'), _day(a['start']), _day(a['end'], True), a.get('query', '')) or '这段时间没有日程'

    def _find_sheet(self, a):
        return google.sheets_find(self.google.of('sheets'), a.get('name', '')) or '没有找到'

    def _read_sheet(self, a):
        return google.sheets_read(self.google.of('sheets'), a.get('sheet', ''), a.get('range', ''))
    # }zh-only
