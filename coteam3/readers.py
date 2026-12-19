"""What an agent can look in, on its owner's computer. Every reader only reads.

A reader answers two questions: can it be used on this computer (ready), and what does it find for these keywords
(search). A hit is {'src', 'label', 'title', 'when', 'text'}: where it is from, a title, a time and an excerpt. Hits
stay on this computer; only the answer its owner confirms leaves it."""
import calendar
import glob
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request

from . import lang

BUDGET = 20           # seconds one reader may spend on one question
SKIP_TYPES = {'tool_result', 'tool_use', 'function_call', 'function_call_output', 'reasoning', 'thinking'}


def excerpt(text, kws, width=170):
    """The part of the text around the first keyword, on one line."""
    flat = re.sub(r'\s+', ' ', text).strip()
    low = flat.lower()
    at = min([i for i in (low.find(k.lower()) for k in kws) if i >= 0] or [0])
    a, b = max(0, at - width), min(len(flat), at + width)
    return ('…' if a else '') + flat[a:b] + ('…' if b < len(flat) else '')


def score(text, kws):
    low = text.lower()
    return sum(1 for k in kws if k.lower() in low)


def _texts(d):
    """The words people and assistants wrote in one line of a session log, without tool calls and their output."""
    if isinstance(d, list):
        for x in d:
            yield from _texts(x)
    elif isinstance(d, dict):
        if d.get('type') in SKIP_TYPES:
            return
        for k, v in d.items():
            if isinstance(v, str):
                if k == 'text' or k in ('content', 'message') and len(v) > 1:
                    yield v
            elif k in ('message', 'content', 'payload', 'item'):
                yield from _texts(v)


def _stamp(d):
    for v in (d.get('timestamp'), (d.get('payload') or {}).get('timestamp') if isinstance(d.get('payload'), dict) else None):
        if isinstance(v, (int, float)):
            return v / 1000 if v > 1e11 else v
        if isinstance(v, str):
            try:
                return calendar.timegm(time.strptime(v[:19], '%Y-%m-%dT%H:%M:%S'))    # logs are in UTC
            except ValueError:
                pass
    return 0


class Reader:
    name, label = '', ''

    def __init__(self, env):
        self.env = env          # {'home': ..., 'state_root': the monitor's state folder, 'config': the plugin's}

    def ready(self):
        """(True, '') or (False, what is still missing, in the page's words)."""
        return True, ''

    def search(self, kws, since, limit=6):
        return []

    def hit(self, title, when, text):
        return {'src': self.name, 'label': self.label, 'title': title, 'when': when, 'text': text}


def _flat(path):
    return re.sub(r'[^a-z0-9]+', '-', (path or '').lower()).strip('-')


def ours(env, folder):
    """Is `folder` one the agent's own sessions run in (sessions.Kept), or the one an assistant keeps their log in?
    Those are what colleagues were told: never a material, or one colleague's answer would be found for another.
    Claude Code and Cursor name the folder after the one the session ran in, flattened; this flattens both."""
    own = env.get('own')
    if not own or not folder:
        return False
    a = _flat(folder)
    # the assistant names the real path: /var/folders/... is /private/var/folders/... on a Mac, and the home folder
    # itself may be reached through a link
    return any(a == b or a.startswith(b + '-') for b in {_flat(own), _flat(os.path.realpath(own))})


class Sessions(Reader):
    """Session logs kept as one JSON object per line."""
    pattern, missing = (), ''

    def files(self):
        return [p for p in glob.glob(os.path.join(self.env['home'], *self.pattern), recursive=True) if not self.ours(p)]

    def ours(self, path):
        """Is this the log of a session the agent itself ran for a colleague (it is then left out)."""
        return False

    def title(self, path):
        return self.label

    def ready(self):
        return (True, '') if self.files() else (False, lang.t(self.missing))

    def search(self, kws, since, limit=6):
        low = [k.lower() for k in kws]
        raw = low + [json.dumps(k)[1:-1].lower() for k in kws]        # Chinese may be stored as \uXXXX
        end, found = time.time() + BUDGET, []
        recent = sorted(((os.path.getmtime(p), p) for p in self.files()), reverse=True)
        for mtime, path in recent[:400]:
            if mtime < since or time.time() > end:
                break
            best = None
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    for line in f:
                        ll = line.lower()
                        if not any(k in ll for k in raw):
                            continue
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        text = ' '.join(_texts(d))
                        n = score(text, kws)
                        if n and (best is None or n > best[0]):
                            best = (n, _stamp(d) or mtime, text)
            except OSError:
                continue
            if best:
                found.append((best[0], best[1], self.hit(self.title(path), best[1], excerpt(best[2], kws))))
        return [h for _, _, h in sorted(found, key=lambda x: (x[0], x[1]), reverse=True)[:limit]]


# Text the assistants put into the person's turn themselves: instructions files, context, commands. Not what they said.
INJECTED = re.compile(r'^\s*(<[a-z_-]+[ >]|# AGENTS\.md|Caveat:|\[Request interrupted)', re.I)
CURSOR_WRAP = re.compile(r'<timestamp>.*?</timestamp>|</?user_query>', re.S)


def own_words(d):
    """(seconds or 0, the text) of what the person typed in one line of a Claude Code, Codex or Cursor log, or None
    when the line is something else: the assistant, a tool call or its output, or context the assistant added."""
    if not isinstance(d, dict):
        return None
    payload = d.get('payload') if isinstance(d.get('payload'), dict) else {}
    if d.get('type') == 'user' or d.get('role') == 'user':                          # Claude Code, Cursor
        if d.get('isMeta') or d.get('isSidechain'):
            return None
        content = (d.get('message') or {}).get('content') if isinstance(d.get('message'), dict) else None
    elif d.get('type') == 'response_item' and payload.get('type') == 'message' and payload.get('role') == 'user':   # Codex
        content = payload.get('content')
    elif d.get('type') == 'event_msg' and payload.get('type') == 'user_message':                 # Codex, older logs
        content = payload.get('message')
    else:
        return None
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        if any(isinstance(c, dict) and c.get('type') == 'tool_result' for c in content):
            return None
        parts = [c.get('text') for c in content if isinstance(c, dict) and c.get('type') in ('text', 'input_text')]
    else:
        return None
    text = CURSOR_WRAP.sub('', '\n'.join(p for p in parts if isinstance(p, str))).strip()
    if not text or INJECTED.match(text):
        return None
    return _stamp(d), re.sub(r'\s+', ' ', text)


class ClaudeSessions(Sessions):
    name, label = 'claude', 'Claude Code 会话'       # zh-only: the label of what it found, for the agent
    pattern, missing = ('.claude', 'projects', '*', '*.jsonl'), lang.N_('这台电脑上没有 Claude Code 的会话记录')

    def ours(self, path):
        return ours(self.env, os.path.basename(os.path.dirname(path)))

    def title(self, path):
        folder = os.path.basename(os.path.dirname(path))
        home = re.sub(r'[/.]', '-', self.env['home'])
        return 'Claude 会话 · ' + (folder[len(home):] if folder.startswith(home) else folder).strip('-')        # zh-only: for the agent


class CodexSessions(Sessions):
    name, label = 'codex', 'Codex 会话'      # zh-only: the label of what it found, for the agent
    pattern, missing = ('.codex', 'sessions', '**', '*.jsonl'), lang.N_('这台电脑上没有 Codex 的会话记录')

    def ours(self, path):
        """Codex keeps its logs by date; the first line says the folder the session ran in."""
        if not self.env.get('own'):
            return False
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                d = json.loads(f.readline() or '{}')
        except (OSError, ValueError):
            return False
        cwd = (d.get('payload') or {}).get('cwd') if isinstance(d, dict) and isinstance(d.get('payload'), dict) else ''
        return ours(self.env, cwd)


class CursorSessions(Sessions):
    name, label = 'cursor', 'Cursor 会话'        # zh-only: the label of what it found, for the agent
    pattern = ('.cursor', 'projects', '*', 'agent-transcripts', '*', '*.jsonl')
    missing = lang.N_('这台电脑上没有 Cursor 的会话记录')

    def title(self, path):
        return 'Cursor 会话 · ' + path.split(os.sep + 'projects' + os.sep)[-1].split(os.sep)[0]        # zh-only: for the agent

    def ours(self, path):
        return ours(self.env, path.split(os.sep + 'projects' + os.sep)[-1].split(os.sep)[0])


class Memory(Reader):
    name, label = 'memory', '记忆'       # zh-only: the label of what it found, for the agent

    def files(self):
        h = self.env['home']
        return ([p for p in glob.glob(os.path.join(h, '.claude', 'projects', '*', 'memory', '*.md'))
                 if not ours(self.env, os.path.basename(os.path.dirname(os.path.dirname(p))))] +
                glob.glob(os.path.join(h, '.codex', 'memories', '**', '*.md'), recursive=True))

    def ready(self):
        return (True, '') if self.files() else (False, lang.t('助手还没有在这台电脑上写过记忆'))

    def search(self, kws, since, limit=6):
        found = []
        for path in self.files():
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    text = f.read(200000)
            except OSError:
                continue
            n = score(text, kws)
            if n:
                when = os.path.getmtime(path)
                found.append((n, when, self.hit('记忆 · ' + os.path.basename(path), when, excerpt(text, kws))))        # zh-only: for the agent
        return [h for _, _, h in sorted(found, key=lambda x: (x[0], x[1]), reverse=True)[:limit]]


class LocalDocs(Reader):
    """Text files in the folders its owner names (config.json: 'local_dirs'). Only inside those folders: a path that
    leads outside, through '..' or a symbolic link, is refused; .git, node_modules and the like, binary files and big
    files are skipped. Without a folder named there is nothing to read."""
    name, label = 'localdocs', '本机文件夹'     # zh-only: the label of what it found, for the agent
    TEXT = ('.md', '.markdown', '.txt', '.csv', '.tsv', '.json', '.html', '.htm', '.yaml', '.yml', '.rst', '.org', '.sql')
    SKIP = {'.git', 'node_modules', '__pycache__', '.venv', 'venv', '.idea', '.vscode', 'dist', 'build', '.cache', '.next'}
    BIG = 1000000

    def roots(self):
        """The folders, as real paths, that exist."""
        raw = self.env['config'].get('local_dirs')
        out = []
        for d in raw if isinstance(raw, list) else []:
            if isinstance(d, str) and d.strip():
                p = os.path.realpath(os.path.expanduser(d.strip()))
                if os.path.isdir(p) and p not in out:
                    out.append(p)
        return out

    def ready(self):
        return (True, '') if self.roots() else (False, lang.t('还没有指定要查的文件夹'))

    def inside(self, path):
        """The root a real path is in, or None."""
        real = os.path.realpath(path)
        return next((r for r in self.roots() if real == r or real.startswith(r + os.sep)), None)

    def shown(self, path):
        """How a file is named to the agent: the folder's name and the path inside it."""
        root = self.inside(path)
        return os.path.join(os.path.basename(root), os.path.relpath(os.path.realpath(path), root)) if root else path

    def resolve(self, given):
        """A path the agent gave ('notes/docs/a.md', or a full one) -> the real file, or None when it is not a
        readable text file inside a configured folder."""
        given = str(given or '').strip()
        cands = [given] if os.path.isabs(given) else [os.path.join(os.path.dirname(r), given) for r in self.roots()] + \
            [os.path.join(r, given) for r in self.roots()]
        for c in cands:
            root = self.inside(c) if os.path.isfile(c) else None
            parts = os.path.relpath(os.path.realpath(c), root).split(os.sep)[:-1] if root else []
            if root and self.textual(c) and not any(x in self.SKIP or x.startswith('.') for x in parts):
                return os.path.realpath(c)
        return None

    def textual(self, path):
        if not path.lower().endswith(self.TEXT):
            return False
        try:
            if os.path.getsize(path) > self.BIG:
                return False
            with open(path, 'rb') as f:
                return b'\0' not in f.read(4096)
        except OSError:
            return False

    def files(self, since=0):
        """(mtime, path) of the text files changed since then, newest first. Symbolic links to folders are not
        followed; a linked file is only taken when it points inside the folder."""
        out, stop = [], time.time() + BUDGET
        for root in self.roots():
            for folder, dirs, names in os.walk(root, followlinks=False):
                dirs[:] = [d for d in dirs if d not in self.SKIP and not d.startswith('.')]
                if time.time() > stop:
                    break
                for n in names:
                    p = os.path.join(folder, n)
                    if not n.lower().endswith(self.TEXT):
                        continue
                    try:
                        m = os.path.getmtime(p)
                    except OSError:
                        continue
                    if m >= since and self.inside(p) and self.textual(p):
                        out.append((m, p))
        return sorted(out, reverse=True)

    @staticmethod
    def title(path, text):
        m = re.search(r'^#\s+(.+)$', text, re.M) or re.search(r'<title>([^<]+)</title>', text, re.I)
        return (m.group(1).strip() if m else os.path.basename(path))[:120]

    def read(self, path, limit=12000):
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read(limit + 1)

    def commits(self, start, end):
        """The commits of this computer's git user in the folders that are git repositories, between start and end:
        [{'folder', 'when', 'subject', 'files'}]."""
        out = []
        for root in self.roots():
            if not os.path.isdir(os.path.join(root, '.git')):
                continue
            try:
                me = subprocess.run(['git', '-C', root, 'config', 'user.email'], capture_output=True, text=True, timeout=5).stdout.strip()
                if not me:
                    continue
                r = subprocess.run(['git', '-C', root, 'log', '--since=@%d' % start, '--until=@%d' % end, '--author=' + me,
                                    '--format=%x00%ct%x09%s', '--name-only', '-n', '60'], capture_output=True, text=True, timeout=15)
            except (OSError, subprocess.SubprocessError):
                continue
            for block in r.stdout.split('\0')[1:]:
                head, _, rest = block.partition('\n')
                when, _, subject = head.partition('\t')
                out.append({'folder': os.path.basename(root), 'when': float(when or 0), 'subject': subject.strip(),
                            'files': [x for x in rest.split('\n') if x.strip()][:10]})
        return out

    def search(self, kws, since, limit=8):
        found, stop = [], time.time() + BUDGET
        for m, p in self.files(since):
            if time.time() > stop:
                break
            try:
                text = self.read(p, 200000)
            except OSError:
                continue
            n = score(text + ' ' + p, kws)
            if n:
                found.append((n, m, self.hit(self.shown(p), m, excerpt(text, kws))))
        return [h for _, _, h in sorted(found, key=lambda x: (x[0], x[1]), reverse=True)[:limit]]


class Notion(Reader):
    """Notion pages, read online: with its owner's Notion account (authorized in the browser, read through Notion's
    MCP server: notion_mcp.py), with a token of their own, or with the one the team shares. In that order."""
    name, label = 'notion', 'Notion'
    API = 'https://api.notion.com/v1/'

    def token(self):
        """(token, API version) for the REST API: '' when there is none, or when the account way is used."""
        return self.found()[:2]

    def found(self):
        """(token, API version, where it is from): 'oauth' its owner's account (no token for the REST API), 'own' a
        token typed in on the settings page, 'team' the one the team shares (so nobody has to be sent a token);
        ('', version, '') when there is none. An account whose authorization ran out is not used."""
        own = self.env.get('notion_own')
        kept = own.read() if own is not None else {}
        if kept.get('way') == 'oauth' and not kept.get('expired'):
            return '', '2022-06-28', 'oauth'
        if kept.get('way') == 'token' and kept.get('token'):
            return kept['token'], '2022-06-28', 'own'
        if self.env['config'].get('notion_token'):           # kept in config.json: a folder with no keychain
            return self.env['config']['notion_token'], '2022-06-28', 'own'
        shared = (self.env.get('team') or {}).get('notion_token')
        if isinstance(shared, str) and shared.strip():
            return shared.strip(), '2022-06-28', 'team'
        return '', '2022-06-28', ''

    def ready(self):
        if self.found()[2]:
            return True, ''
        own = self.env.get('notion_own')
        return False, lang.t('授权过期了，Agent 现在查不到 Notion') if own is not None and own.expired() else lang.t('还没连接')

    def call(self, path, body=None):
        token, version = self.token()
        req = urllib.request.Request(self.API + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={'Authorization': 'Bearer ' + token, 'Notion-Version': version,
                                              'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode('utf-8'))

    def search(self, kws, since, limit=4):
        pages, end = {}, time.time() + BUDGET
        for kw in sorted(kws, key=len, reverse=True)[:3]:
            if time.time() > end:
                break
            try:
                res = self.call('search', {'query': kw, 'page_size': 5, 'filter': {'property': 'object', 'value': 'page'},
                                           'sort': {'direction': 'descending', 'timestamp': 'last_edited_time'}})
            except (urllib.error.URLError, OSError, ValueError):
                continue
            for p in res.get('results', []):
                pages.setdefault(p['id'], p)
        found = []
        for pid, p in list(pages.items())[:limit + 2]:
            if time.time() > end:
                break
            title = ''.join(t.get('plain_text', '') for prop in (p.get('properties') or {}).values()
                            if prop.get('type') == 'title' for t in prop.get('title', []))
            try:
                kids = self.call('blocks/%s/children?page_size=60' % pid).get('results', [])
            except (urllib.error.URLError, OSError, ValueError):
                kids = []
            body = ' '.join(t.get('plain_text', '') for b in kids for t in (b.get(b.get('type'), {}) or {}).get('rich_text', []))
            text = title + ' ' + body
            n = score(text, kws)
            if n:
                when = _stamp({'timestamp': p.get('last_edited_time')})
                found.append((n, when, self.hit('Notion · ' + (title or '未命名'), when, excerpt(body or title, kws))))        # zh-only: for the agent
        return [h for _, _, h in sorted(found, key=lambda x: (x[0], x[1]), reverse=True)[:limit]]


class Sheets(Reader):
    """Rows of the Google Sheets the team named, read with this person's own Google login (the gog command)."""
    name, label = 'sheets', 'Google 表格'      # zh-only: the label of what it found, for the agent

    def gog(self):
        return shutil.which('gog') or next((p for p in ('/opt/homebrew/bin/gog', '/usr/local/bin/gog') if os.path.exists(p)), '')

    def sheets(self):
        return [s for s in self.env['config'].get('sheets', []) if isinstance(s, dict) and s.get('id')]

    def ready(self):
        if not self.sheets():
            return False, lang.t('还差一步：还没有告诉它要查哪几张表')
        return (True, '') if self.gog() else (False, lang.t('还差一步：这台电脑上没有装 gog，或者还没登录 Google'))

    def search(self, kws, since, limit=6):
        found, end = [], time.time() + BUDGET
        for s in self.sheets():
            if time.time() > end:
                break
            try:
                r = subprocess.run([self.gog(), 'sheets', 'get', s['id'], s.get('range', 'A1:Z2000'), '--json', '--no-input'],
                                   capture_output=True, text=True, timeout=25)
                data = json.loads(r.stdout)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue
            rows = data.get('values', []) if isinstance(data, dict) else data if isinstance(data, list) else []
            head = [str(c) for c in rows[0]] if rows else []
            for row in rows[1:]:
                cells = [str(c) for c in row]
                n = score(' '.join(cells), kws)
                if n:
                    line = '；'.join('%s：%s' % (h, c) for h, c in zip(head, cells) if c.strip())[:500]
                    found.append((n, self.hit('表格 · ' + s.get('title', s['id'][:8]), 0, line)))        # zh-only: for the agent
        return [h for _, h in sorted(found, key=lambda x: x[0], reverse=True)[:limit]]


ALL = [ClaudeSessions, CodexSessions, CursorSessions, Memory, Notion, Sheets]


def build(env):
    return [cls(env) for cls in ALL]
