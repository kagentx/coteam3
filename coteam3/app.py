"""The app: everyone has one agent. It takes teammates' questions from the team's relay, looks through its owner's
computer, writes a draft, and sends the answer only after its owner confirmed it. Its owner may switch the confirming
off: a draft the agent is sure of is then sent as it is, marked as one nobody looked at (see _hold).

Who its owner is, is the mail address they logged in with at the relay; which team, the one they made there or were
invited to. Nothing about a question leaves this computer before its owner confirmed (or, with the confirming switched off, before the agent finished a draft it is sure of), except how far
the agent is."""
import json
import os
import platform
import queue
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid

from . import __build__, __version__, agent, connections, google, guard, keychain, lang, models, notion_mcp, readers, relaybox, runner, sessions, talk, tools, usage
from .relaybox import BoxError, Refused, RelayBox

NAME = 40                    # the longest name a person may show
HEARTBEAT = 10 * 60          # how often "this agent is here" is written (one file, overwritten)
HERE = HEARTBEAT + 150       # seen within this long: shown as here
KINDS = ('answered', 'declined', 'talk')
NO_TOOL = lang.N_('这台电脑上还没有能用的起草工具，Agent 写不了草稿，请直接写回答。在「我的 Agent」→「起草工具」里装一个并登录。')
NO_DRAFT = lang.N_('助手这次没有写出草稿（{why}），请直接写回答。')        # agent.py says it under a draft that was not written (_why reads it)
INSTALL_WAIT = 600          # seconds an installer may take
QUICK = 15                   # seconds between two looks while the page is looked at and a question waits
LOOKING = 20                 # the page asks for its state every five seconds: asked within this long, it is being looked at
USAGE_ASK = 3600             # with nothing to send, the relay is still asked this often whether its owner lets it be written down
IN_WINDOW = 600              # the Mac app's window asked for the page's state this long ago at most: its owner uses the Mac app (told to the relay)
OAUTH_WAIT = 10 * 60         # how long a Google connection that was started may take to come back
OPENED = lang.N_('这一类已打开。')
CRED_LABELS = {'gmail': lang.N_('Gmail 邮件'), 'calendar': lang.N_('Google 日历'), 'sheets': lang.N_('Google 表格')}
ROUNDS = 10                  # a session started anew (another assistant, one that cannot go on) gets the last rounds
AT_ONCE = 3                  # drafts written at the same time, each for another colleague
UNSAID_MAX = 2000           # what its owner does not say to colleagues (set_unsaid), as long as a note on a colleague
QUOTE = 1000                 # of an answer a question goes on from, this much is kept with the question
LIMIT = 3                    # questions on hand (not drafted yet) after which colleagues are asked to wait: _full
LOOK_WHILE = 15              # seconds between two looks at the relay while drafts are being written
# what may be done before this computer is in a team, or once the team's list names another computer of its owner
OPEN = ('login-start', 'login-finish', 'logout', 'create-team', 'join-team', 'claim', 'name', 'lang', 'apply', 'apply-mail')
# A browser of this person's is a window of this computer, as this computer's own page is (relay/web.py): it asks,
# through the relay, what the page asks, and is answered the same. Except what is this computer's own business, not
# the page's: who is logged in here and in which team, the quick key of the Mac app, installing a drafting tool (it
# is asked for on this computer), and connecting Notion or Google (they come back to this computer's own page).
BROWSER_READS = {'state', 'thread', 'conv', 'log'}
NOT_FOR_BROWSER = {'login-start', 'login-finish', 'logout', 'create-team', 'join-team', 'claim', 'quick-key',
                   'google-start', 'google-finish', 'notion-start', 'notion-finish', 'notice-said', 'notice-settings', 'notice-test'}
# Google's client files, as the admin's check of one says what is wrong with it (team_google_file)
GOOGLE_WEB_CLIENT = lang.N_('这是「网页应用」类型的客户端，Co Team 3 连不上（Google 只让它回到登记过的固定地址，这个程序的地址每次启动都会变）。回到第 4 步，应用类型选「桌面应用」，重新建一个。')
GOOGLE_REFUSED = {
    'redirect_uri_mismatch': GOOGLE_WEB_CLIENT,
    'invalid_client': lang.N_('Google 说没有这个客户端，可能已经删掉了。回到第 4 步，重新建一个再下载。'),
    'deleted_client': lang.N_('Google 说这个客户端已经删掉了。回到第 4 步，重新建一个再下载。'),
    'disabled_client': lang.N_('Google 说这个客户端已经停用了。在 Google 的客户端页面里重新启用，或者回到第 4 步重新建一个。'),
    'unauthorized_client': lang.N_('Google 不让这个客户端用这种方式登录。回到第 4 步，应用类型选「桌面应用」，重新建一个。'),
}
ASKED_HERE = lang.N_('已在那台电脑上弹出确认，请到那台电脑上点「允许」，之后会开始安装')
# What a browser changes that lets the agent read more, answer without its owner, or say more is done only once its
# owner allows it on this computer (_wider): whoever has their login alone does not get there. What narrows is done at once.
ASKED_CHANGE = lang.N_('已在那台电脑上弹出确认，请到那台电脑上点「允许」，之后才会生效')
SECRET = ('token', 'notion_token')      # of config.json: kept in the keychain when there is one (keychain.py), not in the file
# the keys that bring up the quick question window of the Mac app, anywhere on the computer ('' = none). A short list
# its owner picks from: each is one that macOS and the usual apps leave free.
QUICK_KEYS = (('alt+shift+space', lang.N_('⌥⇧空格')), ('ctrl+shift+space', lang.N_('⌃⇧空格')), ('alt+shift+a', '⌥⇧A'), ('', lang.N_('不用快捷键')))
SAID = {'bad_connect_code': lang.N_('连接码不对或已经过期（10 分钟内有效，只能用一次）。请回到网页重新生成一条命令'), 'bad_email': lang.N_('这不是一个邮箱地址'),
        'wait': lang.N_('验证码刚发过，请等半分钟再试'), 'wrong_code': lang.N_('验证码不对'), 'expired': lang.N_('验证码过期了，请重新获取'),
        'not_allowed': lang.N_('这个中转服务只允许指定后缀的邮箱登录'), 'not_invited': lang.N_('你还没有被邀请进这个团队'), 'not_admin': lang.N_('只有管理员可以做这件事'),
        'last_admin': lang.N_('团队里至少要有一位管理员：先把另一位成员设成管理员'), 'not_member': lang.N_('你不在这个团队里'), 'login': lang.N_('登录过期了，请重新登录'),
        'too_many': lang.N_('验证码要得太频繁了，请一小时后再试'), 'mail_busy': lang.N_('中转服务今天能发的邮件已经发完了，请明天再试'),
        'mail_failed': lang.N_('验证码邮件没有发出去，请稍后再试'), 'invites_limit': lang.N_('今天邀请的人数已经到上限，请明天再邀请'),
        'address_alike': lang.N_('团队里已经有一位邮箱只差标点的成员，用不了这个邮箱'), 'bad_name': lang.N_('团队名字不能是空的'), 'no_team': lang.N_('没有这个团队'),
        'mail_busy_new': lang.N_('今天申请的人太多，明天再来'), 'bad_apply': lang.N_('两道题都要选一个'), 'no_codes': lang.N_('这个服务器建团队不用邀请码'),
        'no_code': lang.N_('你名下现在没有邀请码'),
        'need_code': lang.N_('现在是邀请体验：新建团队要先填邀请码'), 'bad_code': lang.N_('没有这个邀请码，请核对一下'), 'used_code': lang.N_('这个邀请码已经用过了'),
        'code_tries': lang.N_('邀请码填错的次数太多，请一小时后再试'), 'wrong_today': lang.N_('这个邮箱今天输错验证码的次数太多了，请明天再登录'),
        'too_many_waits': lang.N_('这个账号同时开着的连接太多了，请关掉几个窗口或设备再试'), 'too_often': lang.N_('操作太频繁了，请稍后再试'), 'blocked': lang.N_('这个账号已被停用，不能登录'),
        'team_full': lang.N_('团队在服务器上保存的内容已经到上限，请先清空一些不需要的对话'),
        'old_app': lang.N_('这个版本太旧，服务器已经不支持了，请更新应用'), 'relay_fault': lang.N_('服务器出了点问题，请稍后再试')}


def label(email):
    """'mia.lin@example.com' -> 'Mia Lin': the name colleagues see until its owner writes another."""
    return ' '.join(p.capitalize() for p in re.split(r'[._+-]+', (email or '').split('@')[0]) if p) or email or ''


def with_quote(q):
    """A question as the agent that answers it gets it: when its asker went on from one of the answers ("ask on from
    this one"), that answer is said before it."""
    text, quote = q.get('text', ''), ' '.join((q.get('quote') or '').split())
    return lang.t('（接着你之前的这条回答问：「{quote}」）\n{question}', quote=quote[:300] + ('…' if len(quote) > 300 else ''), question=text) if quote else text


def said(e):
    """What a refusal of the relay is called on the page."""
    if e.code == 'seats':           # the team is full: said with its numbers
        m = getattr(e, 'more', None) or {}
        seats, left, asked = m.get('seats'), m.get('left') or 0, m.get('asked') or 1
        if seats is None:
            return lang.t('团队的名额不够，邀请没有发出')
        what = lang.t('免费版的团队最多 {n} 人', n=seats) if m.get('plan') == 'free' else lang.t('这个团队最多 {n} 人', n=seats)
        room = lang.t('还能再邀请 {left} 人，这次填了 {asked} 人', left=left, asked=asked) if left > 0 else lang.t('名额已经用完')
        return lang.t('{what}（已邀请还没加入的也算），{room}，所以一个都没有邀请。{more}', what=what, room=room,
                      more=lang.t('4 人以上的付费版还没有开放。') if m.get('plan') == 'free' else '')
    return lang.t(SAID[e.code]) if e.code in SAID else str(e)


class NotInTeam(Exception):
    """The other person is not in the team: nothing can be written for them."""


class App:
    _in_window = 0                  # when the Mac app's window last asked for the page's state (the page says so: ?w=mac)
    _said_as = None                 # this computer's number, once it said it started for the first time (hello)

    def __init__(self, folder, home=None, vault=None):
        """vault: where what is secret in config.json is kept instead of the file (keychain.Vault); None: in the file."""
        self.dir = folder
        os.makedirs(self.dir, exist_ok=True)
        self.home = home or os.path.expanduser('~')
        self.lock = threading.RLock()          # config and what is kept on this computer
        self.working = threading.Lock()        # one pass of the agent at a time
        self.vault, self._kept = vault, None   # _kept: what the vault holds, as last written or read; None: it is not used
        self.cfg = self._load_cfg()            # {'relay', 'email', 'token', 'team', 'me', 'local_dirs', 'sites'}
        self.local = self._load('local.json')
        self._own_notion()
        self._convs_seen = None                # (what it was read from, the conversations): see _team_convs
        self._looked, self._waits = 0, False   # when the page last asked for its state, and whether a question waited then
        self.aside = lambda fn: threading.Thread(target=self._in_lang(fn), daemon=True).start()      # what a click does not wait for
        self._beating = self._beat_again = False          # _beat_quietly: a card is on its way; another is wanted after it
        self._sending = self._send_again = False          # _send_quietly: the same, for what was written into the conversations
        self._jobs = {}                        # the drafts being written now: question id -> {'conv', 'stop'}
        self._again = set()                    # questions their owner had answered again
        self.kept = sessions.Kept(self.dir)    # each colleague's session, and what its owner wrote about them
        self._settled = False                  # were the switches of sources seen for the first time set yet (_settle)
        # 'see': questions whose draft their owner asked to see (conversation -> question ids); 'unseen': answers
        # that were sent without their owner and that they have not looked at yet (colleague -> answer ids)
        # 'drafts', 'hits', 'redo': by question; 'progress': conversation -> question -> how far (_status)
        for key in ('reads', 'drafts', 'hits', 'models', 'redo', 'see', 'unseen', 'progress'):
            self.local.setdefault(key, {})
        self._one_draft_each()
        self.local.setdefault('hidden', [])          # messages the owner deleted on this side: only not shown here
        # where what a draft looked up is noted while it is written (each colleague's session runs in sessions/): nothing
        # in it outlives a draft, so what is there at a start is left over (by an older version: what it looked up)
        self.work = os.path.join(self.dir, 'work')
        os.makedirs(self.work, exist_ok=True)
        for name in os.listdir(self.work):
            try:
                os.remove(os.path.join(self.work, name))
            except OSError:
                pass
        for cid in [c for c, d in self.local['drafts'].items() if d.get('working')]:     # a pass the last run did not finish
            del self.local['drafts'][cid]
        stale = [k for k in self.local['hits'] if k not in self.local['drafts']]          # what a draft was based on, with no draft
        for k in stale:
            del self.local['hits'][k]
        if stale:
            self._keep()
        self.local.setdefault('machine', uuid.uuid4().hex[:12])       # tells two computers of one person apart
        self.guard = guard.Guard(self.dir, self.local['machine'])      # the team's list it last took
        self._team_seen = None                         # (the sealed file as it was read, what it holds)
        self._roster_rev = None                        # the team's list as the relay numbered it when it was last taken
        self._pending = {}                             # a login that was started: {'email', 'relay'}
        self._mine_seen = {}                           # what the relay last said of this person: {'teams', 'invites', 'need_code'}
        self._mine_at = 0                              # when it was last asked that outside of logging in
        self.usage = usage.Queue(os.path.join(self.dir, 'usage'))     # how it is used, until it reaches the relay
        self._usage_at = 0                             # when what waits there was last sent
        self._via = threading.local()                  # web: what is being done now was asked in a browser (_for_browser)
        self._tools_seen, self._tools_at, self._tools_busy = None, 0, False       # see _tools
        models.KEPT['path'] = os.path.join(self.dir, 'claude-models.json')    # what Claude Code's short names stand for
        # tool -> {'ok', 'why', 'at', 'model'}: whether it wrote when it was last tried (or wrote a draft); see _try_tools
        self._tried = self._load('tool-check.json')
        self._trying = set()
        self._installing = {}                   # tool -> {'at', 'error'}: an install that runs, or ran and failed
        self._events, self._event_n = [], 0             # what its owner should be told of, newest last (see _notice)
        self.watched = 0                                # when a window of the Mac app last asked what to tell its owner
        self.latest = {}                                # what the relay says is newest (run.py keep_updated): {'app', 'url'}
        self._stop = threading.Event()
        self.client = self.box = None
        self._open_box()

    # ---- files on this computer ----
    def _load(self, name):
        try:
            with open(os.path.join(self.dir, name), encoding='utf-8') as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _load_cfg(self):
        """config.json, with what is secret taken from the vault. What a file still holds of it (from before there was
        a vault, or from a time the vault could not be written) is moved there."""
        cfg = self._load('config.json')
        kept = self.vault.read() if self.vault else None
        if kept is None:                # no vault, or it cannot be read now: the file is all there is, and stays so
            return cfg
        self._kept = {k: kept[k] for k in SECRET if kept.get(k)}
        in_file = {k: cfg[k] for k in SECRET if cfg.get(k)}
        cfg = dict(cfg, **dict(self._kept, **in_file))
        if in_file:
            self._save('config.json', cfg)
        return cfg

    def _save(self, name, value):
        path = os.path.join(self.dir, name)
        with self.lock:
            if name == 'config.json' and self._kept is not None:
                secrets = {k: value[k] for k in SECRET if value.get(k)}
                if secrets != self._kept:
                    self._kept = secrets if self.vault.write(secrets) else None       # not written: in the file, as before
                if self._kept is not None:
                    value = {k: v for k, v in value.items() if k not in SECRET}
            fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)       # tokens: the owner only
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(value, f, ensure_ascii=False, indent=1)
            os.replace(path + '.tmp', path)

    def _keep(self):
        with self.lock:
            self._save('local.json', self.local)

    def _own_notion(self):
        """Its owner's own Notion token was kept with the login (config.json, or its keychain item); the reader beside
        the assistant reads neither of them, so on a Mac it never found it. It is kept in notion.json now (its own
        keychain item: notion_mcp.Own), where both read it."""
        token = self.cfg.get('notion_token')
        if not token:
            return
        own = self._notion()
        if not own.way():
            own.keep_token(token)
        if own.way():
            with self.lock:
                self.cfg.pop('notion_token', None)
                self._save('config.json', self.cfg)

    def _notion(self):
        return notion_mcp.Own(self.dir, self._vault_name())

    def _one_draft_each(self):
        """Drafts were kept by conversation, one for all its questions that waited; now there is one for each question.
        A draft kept the old way stays, under its first question, and still answers all it was written for."""
        old = [cid for cid, d in self.local['drafts'].items() if 'conv' not in d]
        for cid in old:
            d = self.local['drafts'].pop(cid)
            if d.get('covers') and not d.get('working'):
                self.local['drafts'][d['covers'][0]] = dict(d, conv=cid)
            hits = self.local['hits'].pop(cid, None)
            if hits and d.get('covers'):
                self.local['hits'][d['covers'][0]] = hits
        for cid in [k for k, r in self.local['redo'].items() if 'conv' not in r]:       # with no question to go with
            del self.local['redo'][cid]
        if old:
            self._keep()

    # ---- the team's list, and what is sealed (guard.py) ----

    def _standing(self):
        """'in': the team's list names this computer. 'other': it names another computer of this person. 'out'."""
        return self.guard.standing(self.key()) if self.configured() else 'out'

    def _people(self):
        """Everyone the team's list names, each with the card their computer signed. Someone whose card is missing,
        or is not what their computer signed, is still listed: as not here."""
        if not self.box:
            return []
        cards = {}
        for doc in self.box.presence():
            card = self.guard.open_card(doc)
            if card and card.get('name'):
                cards[talk.key(card)] = card
        out = [cards.get(who) or {'id': m['id'], 'name': m.get('name') or label(m['id']), 'slug': who, 'seen': 0, 'reads': []}
               for who, m in self.guard.members().items()]
        return sorted(out, key=lambda p: (p['name'].lower(), talk.key(p)))

    def _team_convs(self):
        """The conversations this person takes part in, as the relay gave them to this computer."""
        if not self.box:
            return []
        mine = self.key()
        # Read once for what the copy of the shared repository holds now and the team's list is now; the page asks
        # every few seconds, and nothing of this changes in between. Nobody who gets the list changes it.
        mark = (id(self.box), self.box.rev, self.guard.version(), mine)
        if self._convs_seen and self._convs_seen[0] == mark:
            return self._convs_seen[1]

        def opener(cid, kind, doc):
            two = guard.pair(cid)
            if not two or mine not in two:
                return None
            return self.guard.open(cid, kind, two[1] if two[0] == mine else two[0], doc)[0]
        members = self.guard.members()          # a folder anyone made in the name of someone who is not in the team, with
        out = [c for c in talk.conversations(self.box, opener, lambda cid: mine in (guard.pair(cid) or ()))       # nothing in it this computer can open, is not one
               if guard.pair(c['id']) == (talk.slug(c['from']), talk.slug(c['to'])) and mine in guard.pair(c['id'])
               and (c['questions'] or c['answers'] or all(who in members for who in guard.pair(c['id'])))]
        self._convs_seen = (mark, out)
        return out

    def _sealed(self, cid, kind, plain, secret):
        """One file of a conversation: who wrote it and when (`plain`), and what it says (`secret`). The relay keeps
        it encrypted and gives it to the two people of the conversation only."""
        two = guard.pair(cid)
        doc = None
        if two and self._standing() == 'in':
            doc = self.guard.seal(cid, kind, two[1] if two[0] == self.key() else two[0], plain, secret)
        if doc is None:
            raise NotInTeam()
        return doc

    def _status(self, cid, qid, state):
        """How far this agent is with a question (None: it no longer says anything of it): for the asker, sealed like
        everything else. One file a conversation says it for each question that waits ('each'); 'state' and 'covers'
        say it of the oldest one, for an older version of the app on the asker's computer."""
        conv = self._conv(cid)
        wait = [q['id'] for q in talk.pending(conv)] if conv else []
        with self.lock:
            each = dict(self.local['progress'].get(cid, {}))
            if state:
                each[qid] = state
            else:
                each.pop(qid, None)
            each = {i: v for i, v in each.items() if i in wait}
            if each:
                self.local['progress'][cid] = each
            else:
                self.local['progress'].pop(cid, None)
            self._keep()
        first = next((i for i in wait if i in each), '')
        try:
            self.box.save({'conv/%s/s.json' % cid: self._sealed(cid, 's', {'at': int(time.time())},
                                                                {'state': each.get(first, 'sent'), 'covers': [first] if first else [], 'each': each})},
                          'progress: ' + cid)          # how far it is, is sealed: the message must not say it either
        except NotInTeam:
            pass

    @staticmethod
    def _shown(who, names):
        return names.get(talk.slug(who)) or (label(who) if '@' in (who or '') else who)

    def data_home(self):
        """Where this person's own materials are (sessions, memories, a credential file). It is the home folder. A
        simulated colleague, a second instance on one computer made to try the plugin with someone to talk to, names
        a folder of its own in config.json ('data_home'), so that it answers from sample material and not from the
        real owner's. The assistants themselves still run as the real owner: only what they may read is elsewhere."""
        return self.cfg.get('data_home') or self.home

    def _reader(self):
        """What can be read here, as the settings page shows it (tools.Reader reads the switches and connections)."""
        return tools.Reader(self.dir, self.data_home(), vault=self._vault_name())

    def _vault_name(self):
        """What the keychain items of this computer's secrets are named by; None: they are files in its folder."""
        return getattr(self.vault, 'service', None)

    def _secret(self, name):
        """team.json, google.json, google-client.json: in the keychain on a Mac, else a file (keychain.Doc)."""
        return keychain.Doc(self.dir, name, self._vault_name())

    def _settle(self):
        """A source's switch is set the first time the source is seen: on when it can be read then, off when it
        cannot. It is never left "on" for something that cannot be read, so a source that becomes readable later
        by itself (an assistant installed afterwards, chats that start to arrive) does not open without its owner:
        they switch it on, or they connect it on the settings page, which switches it on (_switch). Once, for an
        installation from before this rule, what is on but cannot be read is switched off."""
        if self._settled or not self.box or not self.box.synced or self._standing() != 'in':
            return          # what the team shares has to be here first (a token from the shared repository makes Notion
        self._team()        # readable), and it is only sealed for a computer the team's list names
        self._settled = True
        old = self.local.get('switch_rule') != 2
        with self.lock:
            changed = old
            for s in self._reader().sources():
                if s['name'] not in self.local['reads'] or old and not s['ok'] and self.local['reads'][s['name']]:
                    self.local['reads'][s['name']] = bool(s['ok']) and s['name'] not in tools.OPT_IN
                    changed = True
            self.local['switch_rule'] = 2
            if changed:
                self._keep()

    def _switch(self, name, on):
        """Its owner connected a source under Personal settings > Credentials (on: connecting it is opening it, without
        a second click on this plugin's page, and the card says so), or took the connection away (off)."""
        with self.lock:
            self.local['reads'][name] = bool(on)
            self._keep()

    # ---- looking for new messages ----
    @property
    def interval(self):
        """Seconds until the next look (the monitor asks after every one). A minute. A quarter of a minute while
        the page is being looked at and a question waits, mine for an answer or someone's for my confirmation: then
        the answer, or how far the other agent is, shows that much sooner."""
        return QUICK if self._waits and time.time() - self._looked < LOOKING else 60

    def kick(self):
        """After its owner did something (asked, confirmed, asked to redo): draft what waits now, not a minute later."""
        def go():
            if self.working.acquire(blocking=False):
                try:
                    self._work(time.time())
                except BoxError:
                    pass
                finally:
                    self.working.release()
        threading.Thread(target=self._in_lang(go), daemon=True).start()

    def _covered(self):
        """The questions a draft is written for or being written for (one each; a draft from an older version of the
        app may cover several)."""
        return {i for qid, d in self.local['drafts'].items() for i in d.get('covers', [qid])}

    def _tidy(self, conv, ids):
        """What no longer waits in a conversation (answered, declined, taken back) leaves no draft and nothing to be
        written again. A draft being written for it is ended by _withdrawn, not here. Under the lock."""
        cid, still, changed = conv['id'], set(ids), False
        for qid, d in list(self.local['drafts'].items()):
            if d.get('conv') != cid or qid in self._jobs:
                continue
            covers = [i for i in d.get('covers', [qid]) if i in still]
            if not covers:
                del self.local['drafts'][qid]
                self.local['hits'].pop(qid, None)
                changed = True
            elif covers != d.get('covers'):
                d['covers'], changed = covers, True
        for qid, r in list(self.local['redo'].items()):
            if r.get('conv') == cid and qid not in still:
                del self.local['redo'][qid]
                changed = True
        see = [i for i in self.local['see'].get(cid, []) if i in still]     # asked to be seen, and waits still
        if see != self.local['see'].get(cid, []):
            if see:
                self.local['see'][cid] = see
            else:
                del self.local['see'][cid]
            changed = True
        if changed:
            self._keep()

    def _next(self, tried, only=None, busy=()):
        """What to draft next, oldest question first: [(when it was asked, conversation, question)], one at most for
        each conversation, because one colleague's questions are answered one after the other, in their session.
        busy: conversations a draft is being written for now. Tidies what no longer waits.
        only(conversation id): which conversations may be drafted now."""
        mine, jobs = self.key(), []
        for conv in self._convs():
            if talk.slug(conv['to']) != mine or only and not only(conv['id']):
                continue
            wait = talk.pending(conv)
            with self.lock:
                self._tidy(conv, [q['id'] for q in wait])
                covered = self._covered()
            if conv['id'] in busy or conv.get('settle', 0) > time.time():    # settle: someone still writing to the bot
                continue
            q = next((q for q in wait if q['id'] not in covered), None)
            if q and q['id'] not in tried:
                jobs.append((q.get('at', 0), conv, q))
        return sorted(jobs, key=lambda j: j[0])

    def _work(self, now, only=None):
        """Draft what waits: AT_ONCE drafts at most at a time, each for another colleague. A draft takes minutes and
        things change meanwhile (a question is added, answered, taken back), so what to do next is read again as soon
        as a draft is done, and every little while as long as one is being written."""
        if self._standing() != 'in':
            return
        tried, running, done = set(), {}, queue.Queue()
        while True:
            free = AT_ONCE - len(running)
            if free > 0:
                for _, conv, q in self._next(tried, only, busy=set(running))[:free]:
                    tried.add(q['id'])
                    t = threading.Thread(target=self._in_lang(self._draft), args=(conv, q, time.time(), done), daemon=True)
                    running[conv['id']] = t
                    t.start()
            self._said_load()
            if not running:
                return
            finished = []
            try:
                finished.append(done.get(timeout=LOOK_WHILE))
                while True:
                    finished.append(done.get_nowait())
            except queue.Empty:
                pass
            for cid in finished:
                running.pop(cid, None)
            try:
                self.box.sync()                 # what arrived or was taken back while it was drafting
            except BoxError:
                pass
            self._withdrawn()

    def _withdrawn(self):
        """The asker deleted a question while its draft is being written, or it was answered meanwhile: that task is
        ended at once and nothing of it is kept. (Looked at every little while as drafts are written, and right after
        a deletion or a confirmation on this computer.)"""
        with self.lock:
            jobs = list(self._jobs.items())
        for qid, job in jobs:
            if job['stop'].is_set():
                continue
            conv = self._conv(job['conv'])
            if not conv or qid not in {q['id'] for q in talk.pending(conv)}:
                job['stop'].set()

    def _draft(self, conv, q, now, done=None):
        stop = runner.Stop()
        with self.lock:
            self._jobs[q['id']] = {'conv': conv['id'], 'stop': stop}
        try:
            self._draft_now(conv, q, now, stop)
        except BoxError:
            pass
        finally:
            with self.lock:
                self._jobs.pop(q['id'], None)
            if done is not None:
                done.put(conv['id'])

    def _rounds(self, conv, qid):
        """The last rounds of a conversation, for a session that starts anew: what was answered (without what either
        side deleted) and my drafts of the questions before this one that its owner did not look at yet."""
        hidden = set(self.local['hidden'])
        out = [tuple(h) for h in talk.history(conv, hidden) if h[0]]       # a round whose questions were deleted: not one
        with self.lock:
            for q in talk.pending(conv):
                d = self.local['drafts'].get(q['id'])
                if q['id'] != qid and d and not d.get('working') and d.get('text') and q['id'] not in hidden:
                    out.append(([q.get('text', '')], d['text'], 'draft'))
        return out[-ROUNDS:]

    def _told(self, conv, peer):
        """What became of the drafts the session wrote for this colleague since it was last told: sent as written,
        changed and then sent, not answered, moved to a talk. ([lines], [question ids])."""
        rec = self.kept.record(peer)
        if not rec.get('id'):
            return [], []
        done, wait = set(rec.get('told', [])), {q['id'] for q in talk.pending(conv)}
        by_q = {q['id']: q for q in conv['questions']}
        lines, ids = [], []
        for t in self.kept.turns(peer):
            qid = t.get('q')
            if t.get('session') != rec['id'] or not qid or qid in done or qid in wait or qid in ids:
                continue
            q, said = by_q.get(qid), [a for a in talk.alive(conv['answers']) if qid in a.get('covers', [])]
            ids.append(qid)
            if not q or q.get('deleted') or not said:
                continue                    # deleted, or its answer was: nothing to say
            a, asked = said[-1], (q.get('text') or t.get('question') or '')[:60]
            how = a.get('kind', 'answered')
            if how == 'declined':
                # what the agent is told in the prompt, in the language it is asked in (agent.py)
                lines.append(lang.t('「{q}」我没有回答，原因：{why}。', q=asked, why=a['text']) if a.get('text') else lang.t('「{q}」我没有回答。', q=asked))
            elif how == 'talk':
                lines.append(lang.t('「{q}」我改成和他当面聊了。', q=asked))
            elif ' '.join((a.get('text') or '').split()) == ' '.join((t.get('draft') or '').split()):
                lines.append(lang.t('「{q}」你的草稿我原样发出了。', q=asked))
            else:
                lines.append(lang.t('「{q}」我改过之后发出的是：{answer}', q=asked, answer=a.get('text', '')))
        return lines, ids

    def _draft_now(self, conv, q, now, stop):
        cid, qid, peer = conv['id'], q['id'], talk.slug(conv['from'])
        with self.lock:
            self.local['drafts'][qid] = {'conv': cid, 'covers': [qid], 'working': True, 'at': now}
            redo = self.local['redo'].get(qid)
        self._status(cid, qid, 'redo' if qid in self._again else 'working')
        names = self._names()
        asked = [(self._shown(q.get('by', ''), names), with_quote(q))]
        # what its owner wants changed stays where it is kept until the draft written with it is kept too: the app
        # may be closed in the minutes between, and the next run has to write this draft again, and for its owner
        tool, log = self.tool(), os.path.join(self.work, 'calls-%s.jsonl' % qid)
        try:
            if not tool:
                out = {'text': '', 'unsure': [], 'note': lang.t(self.NO_TOOL), 'keywords': [], 'hits': []}
            else:
                reader = self._reader()
                use = reader.usable()
                if os.path.exists(log):
                    os.remove(log)
                resume = self.kept.resumable(peer, tool)
                told, told_ids = self._told(conv, peer) if resume else ([], [])
                with runner.stoppable(stop):
                    out = agent.session(tool, self.tool_model(tool), asked, self._rounds(conv, qid),
                                        reader.labels(use), now, self.kept.workspace(peer),
                                        runner.server_args(self.dir, self.data_home(), log, vault=self._vault_name()), [t['name'] for t in reader.tools()],
                                        self.home, (redo['text'], redo['ask']) if redo else None,
                                        about=self.kept.about(peer), told=told, resume=resume, unsaid=self.unsaid())
                out['calls'] = runner.calls(log)
                if not stop.is_set():
                    self._went(tool, out)
                if not stop.is_set() and out.get('text') and out.get('session'):
                    # the session answered: this colleague's next question goes on in it
                    if out.get('went_on'):
                        self.kept.told(peer, told_ids)
                    else:           # a new one: it was given the rounds so far, so what became of them is said
                        self.kept.started(peer, tool, out['session'])
                        self.kept.told(peer, [x['id'] for x in conv['questions'] if x['id'] not in {w['id'] for w in talk.pending(conv)}])
                    self.kept.turn(peer, {'q': qid, 'conv': cid, 'question': q.get('text', ''), 'draft': out['text'],
                                          'tool': tool, 'session': out['session']})
        except Exception as e:      # a draft that fails still has to reach its owner, who can write the answer
            out = {'text': '', 'unsure': [], 'note': lang.t('查资料时出错了：{why}', why=str(e)[:120]), 'keywords': [],
                   'hits': self.local['hits'].get(qid, [])}
            out['_error'] = True
        finally:
            try:
                os.remove(log)
            except OSError:
                pass
        if stop.is_set():                # the question was taken back meanwhile: nothing of this draft is kept
            with self.lock:
                self.local['drafts'].pop(qid, None)
                self.local['hits'].pop(qid, None)
                if self.local['redo'].get(qid) is redo:
                    self.local['redo'].pop(qid, None)
                self._keep()
            return
        result = 'no_tool' if not tool else 'error' if out.pop('_error', False) else 'ok' if out.get('text') else 'failed'

        def done(what):
            """Written down once the draft is dealt with: how it went, how much the agent was unsure of, what became of it."""
            self.note('draft_done', tool=tool or 'none', seconds=max(0, int(time.time() - now)), again=bool(redo), result=result,
                      unsure=len(out.get('unsure') or []), held=what)
        # its owner switched the confirming off: a draft the agent is sure of goes out as it is, and its owner is told.
        # The switch is read once, so that nothing is sent that _hold did not look at.
        auto = not self.confirm_first()
        held = self._hold(conv, qid, out, redo) if auto else ''
        if auto and not held:
            if self._send_unseen(cid, qid, now, out['text'].strip()):
                done('sent')
                self._again.discard(qid)
                self._notice('auto', asked[0][0], peer)
                return
            held = 'gone'                   # something changed in this very moment: looked at below
        if held == 'gone':
            with self.lock:
                still = self._conv(cid)
                if not still or qid not in {x['id'] for x in talk.pending(still)}:
                    d = self.local['drafts'].get(qid)       # answered by its owner or taken back: nobody is told
                    if d and d.get('working') and d.get('at') == now:
                        del self.local['drafts'][qid]
                        self._keep()
                    self._again.discard(qid)
                    done('gone')
                    return
            held = ''                       # it still waits: like any other draft
        done(held or ('gone' if auto else 'confirm'))
        with self.lock:
            if self.local['redo'].get(qid) is redo:
                self.local['redo'].pop(qid, None)       # used
            self.local['drafts'][qid] = {'conv': cid, 'covers': [qid], 'text': out['text'], 'auto': out['text'],
                                         'unsure': out['unsure'], 'keywords': out['keywords'], 'note': out.get('note', ''),
                                         'edited': False, 'at': time.time(), 'tool': tool, 'model': self.tool_model(tool),
                                         'calls': out.get('calls', []), 'sources': out.get('sources', []),
                                         'denied': out.get('denied', []), 'cost': out.get('cost'),
                                         'seconds': out.get('seconds'), 'failed': bool(tool) and not out['text'],
                                         'held': held}
            self.local['hits'][qid] = out['hits']
            self._keep()
        self._again.discard(qid)
        # an assistant that wrote nothing (it failed, its model is not there) is not "a draft waits": the asker is told
        self._status(cid, qid, 'failed' if tool and not out['text'] else 'drafted')
        # its owner is told: a draft waits, or a question does that they have to answer themselves
        self._notice('draft' if out['text'] else 'manual', asked[0][0], peer, unsure=len(out['unsure']))

    def _hold(self, conv, qid, out, redo):
        """Why a finished draft waits for its owner although they switched the confirming off; '' when it does not
        and is sent as it is. It waits when no answer was written ('empty'), when the agent marked something it is
        not sure of ('unsure'), when something it tried was not allowed ('denied'), when its owner asked for this
        draft themselves, by "answer again" or "write it again" ('redo': they asked to see it, which is kept for
        the question until it is dealt with: talk.reopened and local['see']). 'gone': the question no longer waits."""
        if not (out['text'] or '').strip() or out.get('note'):
            return 'empty'
        if out['unsure']:
            return 'unsure'
        if out.get('denied'):
            return 'denied'
        if redo or qid in self.local['see'].get(conv['id'], []):
            return 'redo'
        try:
            self.box.sync()             # a draft takes minutes: what was answered or taken back meanwhile
        except BoxError:
            pass
        now = self._conv(conv['id'])
        if now and qid in talk.reopened(now):
            return 'redo'
        if not now or qid not in {q['id'] for q in talk.pending(now)}:
            return 'gone'
        return ''

    def _send_unseen(self, cid, qid, at, text):
        """Send a finished draft as the answer without its owner. Looked at once more under the lock a confirmation
        takes, so that one question never gets two answers: the draft is still the one being written (its owner did
        not answer meanwhile), the question still waits, the switch is still off. Nothing empty is ever sent.
        -> was it sent."""
        if not text:
            return False
        with self.lock:
            d, c = self.local['drafts'].get(qid), self._conv(cid)
            if self.confirm_first() or not c or not d or not d.get('working') or d.get('at') != at \
                    or qid not in {q['id'] for q in talk.pending(c)}:
                return False
            try:
                aid = self._answer(cid, text, 'answered', [qid], auto=True)
            except NotInTeam:           # the asker left the team meanwhile
                return False
            del self.local['drafts'][qid]
            self._note_answer(c, qid, 'auto', None)
            peer = talk.slug(c['from'])         # the page says so on this colleague's line until its owner looked (seen)
            self.local['unseen'][peer] = (self.local['unseen'].get(peer, []) + [aid])[-50:]
            self._keep()
        self._status(cid, qid, None)
        return True

    # ---- how many questions this agent has on hand: colleagues see it, and ask more once it has fewer ----
    def _load_now(self):
        """Questions colleagues put to this agent (its owner's own not counted) that wait and have no draft yet:
        waiting their turn, or being written."""
        mine, n = self.key(), 0
        with self.lock:
            covered = {i for qid, d in self.local['drafts'].items() if not d.get('working') for i in d.get('covers', [qid])}
        for c in self._convs():
            if talk.slug(c['to']) == mine and talk.slug(c['from']) != mine:
                n += len([q for q in talk.pending(c) if q['id'] not in covered])
        return n

    def _said_load(self):
        """The card says how many questions are on hand: written again as soon as that changes."""
        if self.box and self._standing() == 'in' and self._load_now() != self.local.get('load_said'):
            try:
                self._beat(time.time(), force=True)
            except BoxError:
                pass

    def _on_hand(self, who):
        """How many questions the agent of `who` has on hand (not drafted yet, whoever asked them), as far as this
        computer knows: what their card says, and mine that went out after it was written. None while they are not
        here: then the questions wait for them, however many."""
        if who == self.key():
            return None
        card = next((p for p in self._people() if talk.key(p) == who), None)
        if not card or time.time() - card.get('seen', 0) >= HERE:
            return None
        n = int(card.get('load') or 0)
        said_at = card.get('load_at') or card.get('seen', 0)          # a card of an older app says whole seconds only
        c = self._conv('p-%s--%s' % (self.key(), who))
        if c:
            at = talk.progress(c)
            n += len([q for q in talk.pending(c) if q.get('at', 0) > said_at and at.get(q['id']) == 'sent'])
        return n

    def _mine_open(self, who):
        """My questions to `who` that their agent has no draft of yet (not picked up, or being written): they are
        among what it has on hand (_on_hand), so they are not ahead of me."""
        c = self._conv('p-%s--%s' % (self.key(), who)) if who != self.key() else None
        if not c:
            return 0
        at = talk.progress(c)
        return len([q for q in talk.pending(c) if at.get(q['id']) in ('sent', 'added', 'working', 'redo')])

    def _ahead(self, who):
        """How many questions of others the agent of `who` has on hand: a question of mine waits behind them. None
        while they are not here."""
        n = self._on_hand(who)
        return None if n is None else max(0, n - self._mine_open(who))

    def _full(self, who):
        """Does the agent of `who` have LIMIT questions on hand? Only while they are here (_on_hand)."""
        n = self._on_hand(who)
        return n is not None and n >= LIMIT

    def _answer(self, cid, text, kind, covers, auto=False):
        """Write an answer into a conversation, on this computer; the next sync takes it to the relay. auto: nobody
        confirmed it, the agent's draft was sent as it is. The answer says so, for both people of the conversation
        (not to be mixed up with a draft's 'auto', which is the text as the agent wrote it). -> the answer's id."""
        now, aid = time.time(), talk.new_id()
        said = {'text': text, 'kind': kind, 'covers': covers}
        if auto:
            said['auto'] = True
        self.box.save({'conv/%s/a-%s.json' % (cid, aid): self._sealed(cid, 'a', {'id': aid, 'by': self.uid(), 'at': now}, said)},
                      'answer: ' + cid, send=False)
        return aid

    FEED_NAME = re.compile(r'^[a-z0-9][a-z0-9-]{0,39}$')

    def _conv(self, cid):
        return next((c for c in self._convs() if c['id'] == cid), None) if self.box else None

    # ---- who is in the team: for the one who looks after it ----

    def _draft_view(self, cid, q):
        """What the owner sees of the draft for one question: only ever shown on this computer."""
        qid = q['id']
        with self.lock:
            d = self.local['drafts'].get(qid)
            return {'q': qid, 'working': not d or bool(d.get('working')), 'text': (d or {}).get('text', ''),
                    'covers': (d or {}).get('covers', [qid]),        # what a confirm answers
                    'unsure': (d or {}).get('unsure', []), 'edited': bool((d or {}).get('edited')),
                    'keywords': (d or {}).get('keywords', []), 'note': (d or {}).get('note', ''),
                    **{k: (d or {}).get(k) for k in ('tool', 'model', 'calls', 'sources', 'denied', 'cost', 'seconds')},
                    'failed': bool(d and not d.get('working') and d.get('failed')),
                    'held': (d or {}).get('held', '') if d and not d.get('working') else '',     # why it was not sent by itself (_hold)
                    # being written because its owner asked for it: it waits for them whatever the switch says
                    'redo': bool(not d or d.get('working')) and bool(qid in self._again or qid in self.local['redo']
                                                                     or qid in self.local['see'].get(cid, [])),
                    'hits': self.local['hits'].get(qid, []) if d and not d.get('working') else []}

    def _drafted(self, cid, wait):
        """The questions that wait and the draft of each: [(question, view)], oldest first. A draft from an older
        version of the app that answers several is shown once, with its first question."""
        out, inside = [], set()
        with self.lock:
            for q in wait:
                if q['id'] in inside:
                    continue
                d = self.local['drafts'].get(q['id'])
                inside |= set((d or {}).get('covers', []))
                out.append((q, self._draft_view(cid, q)))
        return out

    def conv_view(self, cid):
        c, mine = self._conv(cid), self.key()
        if not c or mine not in (talk.slug(c['from']), talk.slug(c['to'])):       # someone else's: as if it were not there
            return 404, {'error': lang.t('找不到这段对话')}
        wait = talk.pending(c)
        hidden = set(self.local['hidden'])
        names = self._names()
        out = dict(talk.summary(c), messages=[dict(m, by=self._shown(m['by'], names)) for m in talk.messages(c) if not talk.gone(m, hidden)], asker=talk.slug(c['from']) == mine,
                   answerer=talk.slug(c['to']) == mine, draft=None, drafts=[])
        if out['answerer'] and wait:
            out['drafts'] = [dict(v, question=q.get('text', '')) for q, v in self._drafted(cid, wait)]
            out['draft'] = out['drafts'][0]         # the oldest question's
        return 200, out

    # ---- colleagues: one line and one conversation each ----
    def _has_app(self, who):
        """Did `who` ever use the Mac app in this team (the team's list names a computer of theirs). Someone who did
        not only uses a browser: no agent drafts for them, they answer themselves."""
        return bool((self.guard.members().get(who) or {}).get('device'))

    def _colleagues(self, ppl):
        """The people on the left of the page: everyone who has the plugin and is connected to the same shared
        repository, by name, the owner last (asking yourself is a way to try it). Nobody keeps a list: someone who
        installs it shows up for everybody."""
        mine = self.key()
        return [p for p in ppl if talk.key(p) != mine] + [p for p in ppl if talk.key(p) == mine]

    def _colleague(self, card, incoming, asked, mine, unseen=0):
        """unseen: how many answers to this colleague were sent without their owner, who has not looked at them yet."""
        who, name = talk.key(card), card['name']
        theirs = [c for c in incoming if talk.slug(c['from']) == who and c['waiting']]
        my = [c for c in asked if talk.slug(c['to']) == who and c['waiting'] and who != mine]
        return {'name': name, 'slug': who, 'id': card.get('id', ''), 'me': who == mine, 'installed': bool(card), 'app': self._has_app(who), 'online': bool(card and card['online']),
                'seen': (card or {}).get('seen', 0), 'reads': [lang.t(x) for x in (card or {}).get('reads', [])],     # in my language
                'auto': bool((card or {}).get('auto')),          # their agent answers without them when it is sure
                'need': sum(c.get('ready', 0) for c in theirs),            # drafts that wait for the owner
                'cooking': len([c for c in theirs if c['draft'] != 'ready']),
                # of those that wait for the owner: how many places the agent was not sure of, and is one without a draft
                'unsure': sum(c.get('unsure', 0) for c in theirs if c['draft'] == 'ready'),
                'manual': any(c.get('manual') for c in theirs),
                'sent_unseen': unseen,
                'asking': my[0]['state'] if my else ''}

    def delete(self, b):
        """Delete for everyone: some messages ({'ids': [...]}) or the whole conversation with one colleague ({'with':
        who, 'all': True}). What a message said is taken out of the shared repository, so after their next fetch it is
        gone on the other person's computer too; an empty mark stays in its file (talk.alive). Either of the two may
        delete any message of their conversation, whoever sent it; a third person none. The whole conversation takes
        the messages this computer cannot open with it (sealed for a former computer whose key is not here): "all
        messages" means those too, and otherwise the line that says they cannot be opened could never be cleared.
        One message at a time, only what is shown can be picked, so they stay. Deleting a question that
        still waits ends the agent's task that runs for it and drops its draft, on whichever computer that is
        (_withdrawn, _next)."""
        mine, now, files = self.key(), int(time.time()), {}
        who = self._who(b.get('with', '')) if b.get('all') else None
        want = None if b.get('all') else {i for i in b.get('ids') or [] if isinstance(i, str)}
        for c in self._team_convs():
            frm, to = talk.slug(c['from']), talk.slug(c['to'])
            if mine not in (frm, to) or who is not None and {frm, to} != {mine, who}:
                continue
            wait = {q['id'] for q in talk.pending(c)}
            for m in c['questions'] + c['answers']:
                if m.get('deleted') or want is not None and m['id'] not in want:
                    continue
                mark = {k: m[k] for k in ('id', 'by', 'at') if k in m}          # sealed too, so that only one of the two
                files[m['rel']] = self._sealed(c['id'], 'q' if m in c['questions'] else 'a',      # can have written the mark
                                               dict(mark, deleted=now, deleted_by=self.uid()),
                                               {k: m[k] for k in ('kind', 'covers') if k in m})
            for x in c.get('shut', []) if who is not None else []:           # what it said was never read here: only the mark
                mark = {k: x[k] for k in ('id', 'by', 'at') if x.get(k) is not None}
                files[x['rel']] = self._sealed(c['id'], x['kind'], dict(mark, deleted=now, deleted_by=self.uid()), {})
        if not files:
            return 200, {'ok': True, 'ids': []}
        self.box.save(files, 'delete: %d' % len(files), send=False)
        self._send_quietly()
        self._withdrawn()           # the task that runs here for a deleted question is ended at once
        self.kick()                 # a draft that was already written for it is dropped
        return 200, {'ok': True, 'ids': [f['id'] for f in files.values()]}

    def hide(self, b):
        """How deleting was before it became for everyone (kept for what was deleted then, and to bring it back).
        Delete on this side only: some messages ({'ids': [...]}), or the whole conversation with one colleague
        ({'with': name, 'all': True}); {'ids': [...], 'undo': True} brings them back. Nothing is taken out of the
        shared repository: the other person still has the conversation."""
        mine = self.key()
        own = {}                                    # message id -> may it be deleted
        who = self._who(b.get('with', '')) if b.get('all') else None
        for c in self._convs():
            frm, to = talk.slug(c['from']), talk.slug(c['to'])
            if mine not in (frm, to) or who is not None and {frm, to} != {mine, who}:
                continue
            for m in talk.messages(c):
                own[m['id']] = not (m['kind'] == 'q' and m.get('waiting') and to == mine)
        ids = [i for i in (list(own) if b.get('all') else b.get('ids') or []) if isinstance(i, str) and i in own]
        with self.lock:
            now = set(self.local['hidden'])
            if b.get('undo'):
                now -= set(ids)
            else:
                ids = [i for i in ids if own[i] and i not in now]
                now |= set(ids)
            self.local['hidden'] = sorted(now)
            self._keep()
        return 200, {'ok': True, 'ids': ids}

    def thread_view(self, name):
        """The one conversation with a colleague: what I asked their agent and what they asked mine, in order.
        A draft for a question of theirs is in it only here, on this computer."""
        if not self.configured() or not name:
            return 400, {'error': lang.t('要说是和谁的对话')}
        mine, who, now = self.key(), self._who(name), time.time()
        msgs, zones, asking, hidden, names, locked, pace = [], [], None, set(self.local['hidden']), self._names(), 0, []
        for c in self._convs():
            frm, to = talk.slug(c['from']), talk.slug(c['to'])
            if {frm, to} != {mine, who}:
                continue
            locked += c['locked']
            wait = talk.pending(c)
            for m in talk.messages(c):
                if talk.gone(m, hidden):
                    continue
                out = m['kind'] == 'q' if mine == who else talk.slug(m['by']) == mine
                # either of the two may delete any message of their conversation
                msgs.append(dict(m, by=self._shown(m['by'], names), conv=c['id'], out=out, deletable=True,
                                 again=m['kind'] == 'q' and to == mine and not m['waiting']))       # mine to answer again
            if wait and to == mine:         # one for each question: each is answered on its own
                zones += [{'conv': c['id'], 'q': q['id'], 'from': self._shown(c['from'], names), 'questions': [q['text']],
                           'draft': v} for q, v in self._drafted(c['id'], wait)]
            if wait and frm == mine and mine != who:
                asking = {'conv': c['id'], 'state': talk.state(c), 'waiting': len(wait)}
            if frm == mine and mine != who:
                pace = talk.pace(c, now)
        card = next((p for p in self._people() if talk.key(p) == who), None)
        return 200, {'with': (card or {}).get('name') or self._shown(name, names), 'slug': who, 'me': mine == who, 'installed': bool(card), 'app': self._has_app(who), 'locked': locked,
                     'online': bool(card and now - card.get('seen', 0) < HERE), 'seen': (card or {}).get('seen', 0),
                     'reads': [lang.t(x) for x in (card or {}).get('reads', [])], 'auto': bool((card or {}).get('auto')), 'messages': sorted(msgs, key=lambda m: (m['at'], m['kind'] == 'a')),
                     'zones': zones, 'asking': asking, 'unsent': self.box.unsent,      # unsent: written here, not in the shared repository yet
                     'full': self._full(who), 'limit': LIMIT,           # their agent has as many questions on hand as it takes
                     'load': self._on_hand(who),        # how many it has (None: they are not here)
                     'ahead': self._ahead(who),         # of those, how many are others': mine wait behind them
                     'mine_open': self._mine_open(who),     # mine that it has not written a draft of yet
                     'pace': [int(x) for x in pace],    # seconds each of their answers to me took, the last 30 days
                     'about': self.kept.about(who) if who != mine else ''}      # what its owner wrote about this colleague

    def _question(self, cid, text, now, quote=''):
        """quote: the answer this question goes on from, as its asker picked it ("ask on from this one")."""
        qid = talk.new_id(now)
        said = dict({'text': text}, **({'quote': quote} if quote else {}))
        return {'conv/%s/q-%s.json' % (cid, qid): self._sealed(cid, 'q', {'id': qid, 'by': self.uid(), 'at': now}, said)}

    def _too_many(self, who):
        name = next((p['name'] for p in self._people() if talk.key(p) == who), who)
        return 409, {'error': lang.t('{name} 的 Agent 手上已经有 {n} 个问题，稍后再问', name=name, n=LIMIT), 'full': True}

    def ask(self, b):
        """Ask a colleague's agent. There is one conversation with each colleague (one in each direction), so a new
        question goes on in it: the agent has the earlier rounds, and each question gets its own answer. While their
        agent has LIMIT questions on hand, nothing more is sent (_full)."""
        to, text = str(b.get('to', '')).strip(), str(b.get('text', '')).strip()
        quote = str(b.get('quote') or '').strip()[:QUOTE]
        if not self.configured() or not to or not text:
            return 400, {'error': lang.t('要选一个人，并写下问题')}
        who = self._who(to)
        member = self.guard.members().get(who)
        if not member:                  # joined a moment ago, perhaps: look once more before saying no
            self.box.sync()
            self._look(force=True)
            member = self.guard.members().get(who)
        if not member:
            return 409, {'error': lang.t('对方现在不在团队名单里，发不过去')}
        to = member['id']               # the repository holds accounts: a name may change, or be used twice
        if self._full(who):
            return self._too_many(who)
        now, cid = time.time(), 'p-%s--%s' % (self.key(), who)
        files = self._question(cid, text, now, quote)
        if self.box.read('conv/%s/meta.json' % cid) is None:
            files['conv/%s/meta.json' % cid] = {'id': cid, 'from': self.uid(), 'to': to, 'at': now}
        self.box.save(files, 'ask: %s -> %s' % (self.uid(), to), send=False)
        self.note('ask', to='self' if who == self.key() else 'colleague', more=False, quote=bool(quote), via=self._from())
        self._send_quietly()        # the page has its answer now; the question goes out behind it
        self.kick()                 # asking yourself, to try it out, is answered here
        return 200, {'ok': True, 'id': cid}

    def follow(self, b):
        c, text = self._conv(str(b.get('id', ''))), str(b.get('text', '')).strip()
        if not c or not text or talk.slug(c['from']) != self.key():
            return 400, {'error': lang.t('只能在自己问的对话里接着问，并且要写下问题')}
        if self._full(talk.slug(c['to'])):
            return self._too_many(talk.slug(c['to']))
        quote = str(b.get('quote') or '').strip()[:QUOTE]
        self.box.save(self._question(c['id'], text, time.time(), quote), 'ask more: ' + c['id'], send=False)
        self.note('ask', to='self' if talk.slug(c['to']) == self.key() else 'colleague', more=True, quote=bool(quote), via=self._from())
        self._send_quietly()
        self.kick()
        return 200, {'ok': True}

    def _which(self, c, b):
        """The question a click is about: {'q': id}; without one (a page of an older version), the oldest that waits."""
        wait = [q['id'] for q in talk.pending(c)] if c else []
        qid = str(b.get('q') or '')
        return qid if qid else (wait[0] if wait else '')

    def edit_draft(self, b):
        qid = self._which(self._conv(str(b.get('id', ''))), b)
        text = str(b.get('text', ''))
        with self.lock:
            d = self.local['drafts'].get(qid)
            if not d or d.get('working'):
                return 409, {'error': lang.t('草稿还没写好')}
            d['text'], d['edited'] = text, text != d.get('auto', '')
            self._keep()
        return 200, {'ok': True}

    def confirm(self, b):
        """Its owner answered one question ({'id': conversation, 'q': question}): only now does anything about the
        answer leave this computer. What waits is read again under the lock, and the answer is written under it: the
        agent may have sent this draft itself a moment ago (_send_unseen), and one question gets one answer."""
        c, kind, text = self._conv(str(b.get('id', ''))), b.get('kind', 'answered'), str(b.get('text', '')).strip()
        if not c or talk.slug(c['to']) != self.key() or kind not in KINDS:
            return 400, {'error': lang.t('只能确认问自己的问题')}
        if not talk.pending(c):
            return 409, {'error': lang.t('这段对话里没有等回答的问题')}
        if kind == 'answered' and not text:
            return 400, {'error': lang.t('回答是空的')}
        with self.lock:
            c = self._conv(c['id']) or c
            ids = [q['id'] for q in talk.pending(c)]
            if not ids:
                return 409, {'error': lang.t('这段对话里没有等回答的问题')}
            qid = self._which(c, b)
            if qid not in ids:
                return 409, {'error': lang.t('这个问题已经回答过了，或者对方删掉了')}
            d = self.local['drafts'].get(qid)
            covers = [i for i in d['covers'] if i in ids] if d and not d.get('working') and d.get('covers') else [qid]
            shown = b.get('covers')
            if kind == 'answered' and isinstance(shown, list):      # the page says which questions its draft answers
                covers = [i for i in covers if i in shown]
                if not covers:
                    return 409, {'error': lang.t('这份草稿对应的问题已经变了，请等新草稿写好再发')}
            self._answer(c['id'], text, kind, covers)
            ready = d if d and not d.get('working') and (d.get('auto') or '').strip() else None
            how = {'declined': 'declined', 'talk': 'talk'}.get(kind) or ('own' if not ready else
                                                                         'as_is' if ' '.join(text.split()) == ' '.join(ready['auto'].split()) else 'edited')
            self._note_answer(c, covers[0] if covers else qid, how, ready)
            for i in covers:
                self.local['drafts'].pop(i, None)
                self.local['hits'].pop(i, None)
                self.local['redo'].pop(i, None)     # what was to be written again was dealt with by its owner
            left = [i for i in self.local['see'].get(c['id'], []) if i not in covers]
            self.local['see'].pop(c['id'], None)
            if left:
                self.local['see'][c['id']] = left
            self._keep()
        self._send_quietly()
        self._withdrawn()           # a draft being written for a question now answered is ended at once
        self.kick()                 # the next question of this colleague is drafted, if it is not already
        return 200, {'ok': True}

    def _note_answer(self, c, qid, how, draft):
        """An answer went out: how, and how long after its question (and after the draft, when there was one)."""
        now = time.time()
        asked = next((q.get('at') for q in c.get('questions', []) if q.get('id') == qid), None) or now
        self.note('answer_sent', how=how, total_s=max(0, int(now - asked)), wait_s=max(0, int(now - draft['at'])) if draft else 0,
                  to_self=talk.slug(c['from']) == talk.slug(c['to']), via=self._from())

    def set_local_dirs(self, b):
        """The folders on this computer the agent may look in: {'dirs': [path, ...]}. Each has to be a folder here;
        an empty list means none."""
        dirs = [str(d).strip() for d in (b.get('dirs') or []) if str(d).strip()][:10]
        bad = [d for d in dirs if not os.path.isdir(os.path.expanduser(d))]
        if bad:
            return 400, {'error': lang.t('这些不是这台电脑上的文件夹：{list}', list=('、' if lang.now() == 'zh' else ', ').join(bad))}
        with self.lock:
            if dirs:
                self.cfg['local_dirs'] = dirs
            else:
                self.cfg.pop('local_dirs', None)
            self._save('config.json', self.cfg)
        return 200, {'ok': True, 'dirs': readers.LocalDocs({'config': self.cfg, 'home': self.data_home()}).roots()}

    def set_reads(self, b):
        name = str(b.get('name', ''))
        if name not in tools.NAMES and not (name.startswith(connections.PREFIX) and self._reader().site(name)):
            return 400, {'error': lang.t('没有这一类资料')}
        on = bool(b.get('on'))
        if on:          # what it needs is looked at now: a source that cannot be read is not switched on
            ok, hint = self._reader().ready(name, live=True)
            if not ok:
                return 409, {'error': lang.t('现在打不开：{why}', why=hint)}
        with self.lock:
            self.local['reads'][name] = on
            self._keep()
        self.note('set_read', kind=name if name in tools.NAMES else 'connection', on=on)
        self._beat_quietly()
        return 200, {'ok': True}

    # ---- what the team shares: put into the shared repository once, so nobody is sent a file or a token ----
    def _mine(self):
        """What this computer has that the team could share: {'google': the client file's content, 'notion': a token}."""
        out = {}
        d = self._secret('google-client.json').read()
        if d and google.client(self.dir, vault=self._vault_name()):
            out['google'] = d
        own = self._notion().read()
        if own.get('way') == 'token' and own.get('token'):
            out['notion'] = own['token']
        return out

    def _team(self):
        """What the team shares, opened for this computer: {} when there is nothing, or nothing sealed for it yet.
        What was opened is also kept on this computer (in the keychain on a Mac: keychain.Doc), for the reader that runs
        beside the assistant (tools.Reader); it stays when the sealed one cannot be opened for a while."""
        doc = self.box.read('team.shared.json') if self.box else None
        mark = (json.dumps(doc, sort_keys=True), self.guard.version())
        if not self._team_seen or self._team_seen[0] != mark:
            value = self.guard.open_team(self.key(), doc) or {}
            self._team_seen = (mark, value)
            if value and self._secret('team.json').read() != value:
                self._secret('team.json').write(value)
        return self._team_seen[1]

    # ---- carrying the keys to another computer, so that what was said before can still be read there ----

    def team_google_file(self, b):
        """The Google client file, chosen on the settings page by who looks after the team ("检查并共用给团队"): checked,
        kept on this computer, and shared with the team in one click. Checked twice before it is shared, so that a
        wrong one is said here, to the admin, and not later to each member who clicks "connect": the file must be of
        a "Desktop app" client (Google refuses a "Web application" one for this program, whose port changes at each
        start), and Google is asked once whether it would show its sign-in page for it (google.check_client)."""
        if not self.admin():
            return 403, {'error': lang.t('只有管理员可以放团队共用的设置')}
        text = b.get('text')
        wrong = {'error': lang.t('这不是 Google 的客户端文件。要的是第 4 步建好客户端后下载的那个 client_secret_….json')}
        if not isinstance(text, str) or len(text) > 20000:
            return 400, wrong
        try:
            d = json.loads(text)
        except ValueError:
            return 400, wrong
        kind = google.kind_of(d)
        v = d[kind] if kind else d
        if not isinstance(v, dict) or not all(isinstance(v.get(k), str) and v.get(k) for k in ('client_id', 'client_secret')):
            return 400, wrong
        if kind == 'web':
            return 400, {'error': lang.t(GOOGLE_WEB_CLIENT)}
        here = str(b.get('origin', '')).rstrip('/')
        here = here if re.match(r'^http://(127\.0\.0\.1|localhost)(:\d+)?$', here) else 'http://127.0.0.1'
        note = ''
        try:
            refused = google.check_client(v['client_id'], here + google.CALLBACK)
        except google.GoogleError as e:
            refused, note = '', lang.t('没能去 Google 检查（{why}），先共用了；成员连不上时再回来换。', why=str(e)[:80])
        if refused:
            return 400, {'error': lang.t(GOOGLE_REFUSED[refused]) if refused in GOOGLE_REFUSED else
                         lang.t('Google 不接受这个客户端（{why}）。回到第 4 步，应用类型选「桌面应用」，重新建一个。', why=refused)}
        self._secret('google-client.json').write(d)
        code, out = self.team_share({'what': 'google'})
        if code != 200:
            return code, out
        return 200, dict(out, message=note or lang.t('Google 的连接已共用给团队。成员现在可以在「能查的资料」里连接自己的 Gmail、日历和表格。'))

    def revise(self, b):
        """Have the assistant write the draft of one question again ({'id': conversation, 'q': question}) with what
        its owner wants changed. It goes on in the same session, which wrote the draft it is to change."""
        cid, ask = str(b.get('id', '')), str(b.get('ask', '')).strip()
        if not ask:
            return 400, {'error': lang.t('先写下要怎么改')}
        if not self.tool():
            return 409, {'error': lang.t(NO_TOOL)}
        qid = self._which(self._conv(cid), b)
        with self.lock:
            d = self.local['drafts'].get(qid)
            if not d or d.get('working'):
                return 409, {'error': lang.t('草稿还没写好')}
            self.local['redo'][qid] = {'text': str(b.get('text') or d.get('text', '')), 'ask': ask, 'conv': cid}
            self.local['see'][cid] = sorted(set(self.local['see'].get(cid, [])) | {qid})   # asked to be seen: not sent without its owner (_hold)
            del self.local['drafts'][qid]
            self.local['hits'].pop(qid, None)
            self._keep()
        self.note('redo', kind='rewrite', via=self._from())
        self.kick()
        return 200, {'ok': True}

    def again(self, b):
        """Have my agent answer a question put to me again, whatever happened to it: answered, declined, moved to a
        talk, its answer deleted. Only the one who was asked does this (it was their slip, the asker does nothing). The
        question waits again, for everyone (a reopen file in the shared repository, talk.unanswered); the new draft
        waits for its owner like any other, and what was answered before stays until its owner deletes it. The last
        answer that was sent goes to the assistant as the version to improve; deleted, it starts from nothing."""
        c, qid, ask = self._conv(str(b.get('id', ''))), str(b.get('q', '')), str(b.get('ask', '')).strip()[:500]
        if not c or talk.slug(c['to']) != self.key():
            return 400, {'error': lang.t('只能重新回答别人问你的问题')}
        q = next((x for x in c['questions'] if x['id'] == qid and not x.get('deleted')), None)
        if not q:
            return 404, {'error': lang.t('这个问题已经被删掉了')}
        wait = [x['id'] for x in talk.pending(c)]
        if qid in wait:
            return 409, {'error': lang.t('这个问题已经在等你确认了，在草稿旁边用「让它重写」')}
        last = [a for a in talk.alive(c['answers']) if qid in a.get('covers', []) and a.get('kind', 'answered') == 'answered']
        text = last[-1].get('text', '') if last else ''
        now, rid = time.time(), talk.new_id()
        try:
            files = {'conv/%s/r-%s.json' % (c['id'], rid): self._sealed(c['id'], 'r', {'id': rid, 'by': self.uid(), 'at': now}, {'covers': [qid]})}
        except NotInTeam:
            return 409, {'error': lang.t('这台电脑还不在团队里')}
        with self.lock:
            if text or ask:
                self.local['redo'][qid] = {'text': text, 'ask': ask or lang.t('重新查一遍最新的资料，重写一份'), 'conv': c['id']}
            old = {a['id'] for a in c['answers'] if qid in a.get('covers', [])}        # being corrected: looked at
            peer = talk.slug(c['from'])
            if old & set(self.local['unseen'].get(peer, [])):
                self.local['unseen'][peer] = [i for i in self.local['unseen'][peer] if i not in old]
            self._keep()
            self._again.add(qid)
        self.box.save(files, 'reopen: ' + c['id'], send=False)
        self._status(c['id'], qid, 'redo')         # it waits again: the asker sees it is being answered again
        self._send_quietly()
        self._withdrawn()
        self.note('redo', kind='again', via=self._from())
        self.kick()
        return 200, {'ok': True}

    # ---- who this is, and which team ----
    def uid(self):
        """The account this person is told apart by: the user id the relay gave it, which no way of logging in
        changes. (Until it is known, on a computer logged in before there were user ids: the address.)"""
        return self.cfg.get('uid') or self.cfg.get('email', '')

    def me(self):
        """The name colleagues see: a label its owner may change."""
        return self.cfg.get('me') or label(self.cfg.get('email', ''))

    def _who(self, text):
        """A colleague as the page or a caller names them: by user id, or by the address they log in with."""
        t = str(text or '').strip().lower()
        if '@' in t:
            found = next((k for k, m in self.guard.members().items() if (m.get('email') or m.get('id')) == t), None)
            if found:
                return found
        return talk.slug(t)

    def _became(self, uid, view):
        """The relay names people by user id now, and this computer still by address: once, everything kept here
        moves over to user ids. The copy of the conversations is fetched again (their names changed at the relay);
        what is kept by conversation or by colleague is renamed; each colleague's assistant session starts anew."""
        to = {talk.slug(m['email']): m['id'] for m in view.get('members') or [] if m.get('email') and m.get('id')}
        to[talk.slug(self.cfg.get('email', ''))] = uid
        conv = lambda cid: 'p-%s--%s' % tuple(to.get(x, x) for x in guard.pair(cid)) if guard.pair(cid) else cid
        with self.lock:
            for d in self.local['drafts'].values():
                d['conv'] = conv(d.get('conv', ''))
            for r in self.local['redo'].values():
                r['conv'] = conv(r.get('conv', ''))
            for key in ('progress', 'see'):
                self.local[key] = {conv(k): v for k, v in self.local[key].items()}
            self.local['unseen'] = {to.get(k, k): v for k, v in self.local['unseen'].items()}
            self.cfg['uid'] = uid
            self._save('config.json', self.cfg)
            self._keep()
        for old, new in to.items():
            self.kept.renamed(old, new, self.home)
        shutil.rmtree(os.path.join(self.dir, 'box'), ignore_errors=True)
        self._open_box()
        self.box.sync()

    def key(self):
        return talk.slug(self.uid())

    def logged_in(self):
        return bool(self.cfg.get('relay') and self.cfg.get('email') and self.cfg.get('token'))

    def configured(self):
        return self.logged_in() and bool(self.cfg.get('team'))

    NO_TOOL = NO_TOOL           # what a question's empty draft says when no assistant could write one (web.py says another)

    def _client(self, url, token=''):
        """How the relay at `url` is reached (web.py: within the relay's own process)."""
        return relaybox.Client(url, token, self._window, lambda: self._new_install() if self.usage_on() else '')

    def _window(self):
        """'mac' while its owner uses the Mac app's window (the relay counts the people who do, by the day), else ''."""
        return 'mac' if self.usage_on() and time.time() - self._in_window < IN_WINDOW else ''

    # ---- the language its owner reads it in (coteam3/lang.py) ----
    def _in_lang(self, fn):
        """`fn` for a thread of its own that does this core's work: what it says is in its owner's language."""
        def run(*a, **kw):
            lang.within(self)
            return fn(*a, **kw)
        return run

    def chosen_lang(self):
        """The language its owner chose ('' until they do): kept on their account, known here from what it last said."""
        return lang.known(self.cfg.get('lang'))

    def lang(self):
        """The one chosen, else that of the window that asks now, else that of the one that asked last."""
        return self.chosen_lang() or getattr(self._via, 'lang', '') or lang.known(self.cfg.get('lang_heard')) or 'zh'

    def _heard(self, heard):
        """What a window said it reads (its Accept-Language), for the request it makes now and for what is said
        without one (a notification, a draft's notes)."""
        code = lang.pick(heard)
        self._via.lang = code
        if code and code != self.cfg.get('lang_heard') and not getattr(self._via, 'web', False):     # a browser's is not this computer's
            with self.lock:
                self.cfg['lang_heard'] = code
                self._save('config.json', self.cfg)

    def set_lang(self, b):
        """{'lang': 'zh' | 'en'}: what its owner reads the app in, on every computer and browser of theirs."""
        code = lang.known(b.get('lang'))
        if not code:
            return 400, {'error': lang.t('没有这种语言')}
        with self.lock:
            self.cfg['lang'] = code
            self._save('config.json', self.cfg)
        if self.client:
            try:
                self.client.call('PUT', '/v1/me/lang', {'lang': code})
            except Refused:
                pass                    # a relay from before languages: this computer keeps it
            except BoxError:
                return 200, {'ok': True, 'lang': code, 'error': lang.t('已换好。现在连不上服务器，你的其他电脑和网页要等连上后才会换。')}
        return 200, {'ok': True, 'lang': code}

    def _lang_said(self, code):
        """The relay said which language its owner chose (maybe on another computer of theirs)."""
        code = lang.known(code)
        if code and code != self.cfg.get('lang'):
            with self.lock:
                self.cfg['lang'] = code
                self._save('config.json', self.cfg)

    # ---- how it is used: written down here, sent to the relay with the next look (coteam3/usage.py) ----
    def usage_on(self):
        """Does its owner let how they use it be written down. On unless they switched it off (kept at the relay,
        for all their computers and browsers; known here from what it last said)."""
        return self.cfg.get('usage') is not False

    def _from(self):
        """Where what is being done now was asked: in a browser, or on this computer."""
        return 'web' if getattr(self._via, 'web', False) else 'mac'

    def note(self, name, **props):
        """One thing that happened (relay/server.py EVENTS says what each may hold). Never a text."""
        if self.usage_on():
            self.usage.add(name, props)

    def _send_usage(self, now):
        """What waits here goes to the relay, a batch at a time. With nothing to send, the relay is still asked once
        in a while whether its owner switched it off or on in another place."""
        if not self.client or not self.configured():
            return
        events, n = self.usage.first() if self.usage_on() else ([], 0)
        if not events and now - self._usage_at < USAGE_ASK:
            return
        self._usage_at = now
        try:
            got = self.client.call('POST', '/v1/teams/%s/events' % self.cfg['team'], {'version': __version__, 'events': events})
        except Refused as e:
            if e.status in (400, 403, 404):     # an older relay, or what it will never take: not sent again and again
                self.usage.drop(n)
            return
        except BoxError:
            return
        self.usage.drop(n)
        self._usage_said(got.get('usage'))
        self._lang_said(got.get('lang'))

    def _usage_said(self, on):
        if not isinstance(on, bool) or on == self.usage_on():
            return
        with self.lock:
            self.cfg['usage'] = on
            self._save('config.json', self.cfg)
        if not on:
            self.usage.clear()

    # ---- this computer: when it ran Co Team 3 for the first time ----
    def install_id(self):
        """A random number for this computer (its data folder), made the first time it is asked for: 'i' and 16 hex digits."""
        path = os.path.join(self.dir, 'install.json')
        with self.lock:
            try:
                with open(path, encoding='utf-8') as f:
                    found = json.load(f)
                if isinstance(found.get('id'), str) and re.match(r'^i[0-9a-f]{16}$', found['id']):
                    return found['id']
            except (OSError, ValueError, AttributeError):
                pass
            made = {'id': 'i' + os.urandom(8).hex(), 'at': time.time()}
            self._save('install.json', made)
            return made['id']

    def _new_install(self):
        """This computer's number, when it was told to the relay as a computer that started for the first time; else ''
        (one that was in use before first starts were counted, or one that has not said it yet)."""
        if self._said_as is None:
            try:
                with open(os.path.join(self.dir, 'install.json'), encoding='utf-8') as f:
                    found = json.load(f)
                self._said_as = found['id'] if found.get('said') else None
            except (OSError, ValueError, KeyError, AttributeError):
                pass
        return self._said_as or ''

    def hello(self, by):
        """The first time Co Team 3 runs on this computer, its relay is told (POST /v1/hello): the random number, the
        version, which program started it ('app' the Mac app, 'agent' the small agent program). Only once someone is
        logged in, and to the relay they logged in at: a computer that is never logged in tells nobody, and one that
        logs in at its company's own relay tells only that one (this is called again by _signed_in). Not when its
        owner switched off what is written down. Said once; tried again at the next start or login."""
        if by not in ('app', 'agent'):          # a core run by hand (a trial, a test): not a computer someone installed it on
            return False
        self._hello_by = by
        path = os.path.join(self.dir, 'install.json')
        known = os.path.exists(path)
        install = self.install_id()
        if not known and self.cfg.get('token'):
            # someone logged in here before this version counted first starts: this computer is not a new one
            with self.lock:
                self._save('install.json', {'id': install, 'said': 0, 'before': True})
            return False
        try:
            with open(path, encoding='utf-8') as f:
                if 'said' in json.load(f):
                    return False
        except (OSError, ValueError):
            pass
        if not self.cfg.get('token') or not self.cfg.get('relay') or not self.usage_on():
            return False            # not yet: said after a login (or never, while what is written down is switched off)
        try:
            relaybox.Client(self.cfg['relay']).call('POST', '/v1/hello', {'install': install, 'version': __version__, 'by': by}, timeout=10)
        except Refused as e:
            if e.status != 404:         # an older relay does not know it: not asked again and again either
                return False
        except BoxError:
            return False
        with self.lock:
            self._save('install.json', {'id': install, 'said': time.time()})
            self._said_as = install
        return True

    # ---- what its owner sends when something is wrong: they read it first ----
    DIAG_LINES = 200

    def _diagnostics(self):
        """What is sent: which version, which system, and the last lines of the Mac app's log and of the agent's."""
        def tail(path):
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    return ''.join(f.readlines()[-self.DIAG_LINES:]).rstrip() or lang.t('（是空的）')
            except OSError:
                return lang.t('（没有这个文件）')
        shell = os.environ.get('COTEAM3_SHELL_LOG') or os.path.expanduser('~/Library/Logs/Co Team 3/shell.log')
        tool = self.tool()
        lines = [lang.t('Co Team 3 诊断信息'), lang.t('时间：{at}', at=time.strftime('%Y-%m-%d %H:%M:%S')),
                 lang.t('版本：{version}（构建 {build}）', version=__version__, build=__build__),
                 lang.t('系统：{system}', system=('macOS ' + platform.mac_ver()[0]) if platform.mac_ver()[0] else platform.platform()),
                 lang.t('起草工具：{tool}', tool=tool or lang.t('没有能用的')),
                 lang.t('中转服务：{relay}', relay=self.cfg.get('relay') or ''),
                 '', lang.t('---- Mac 应用的日志，最后 {n} 行（{path}）----', n=self.DIAG_LINES, path=shell), tail(shell),
                 '', lang.t('---- Agent 的日志，最后 {n} 行（{path}）----', n=self.DIAG_LINES, path=os.path.join(self.dir, 'agent.log')),
                 tail(os.path.join(self.dir, 'agent.log'))]
        return '\n'.join(lines)[-150000:]

    def diagnostics_view(self):
        return 200, {'text': self._diagnostics()}

    def send_diagnostics(self, b):
        """{'text': what the page showed its owner, 'note': what they wrote}: sent to the relay as it is."""
        text, note = str(b.get('text') or ''), str(b.get('note') or '').strip()[:500]
        if not text.strip():
            return 400, {'error': lang.t('没有要发送的内容')}
        if not self.client:
            return 409, {'error': lang.t('要先登录才能发送')}
        try:
            self.client.call('POST', '/v1/diagnostics', {'body': text[:190000], 'note': note, 'version': __version__})
        except Refused as e:
            if e.status == 429:
                return 409, {'error': lang.t('今天已经发过 5 次了，明天再发')}
            raise
        return 200, {'ok': True}

    # ---- the system's notifications: when the Mac app could not show one ----
    NOTICE_SETTINGS = ('x-apple.systempreferences:com.apple.Notifications-Settings.extension',      # macOS 13 and later
                       'x-apple.systempreferences:com.apple.preference.notifications')

    def notice_said(self, b):
        """The Mac app says whether macOS showed a notification ({'shown', 'app'}). Not shown: the page tells its owner
        how to switch them on, and the menu bar shows how many wait; it is not said another way (a script's notification
        goes round what its owner chose in the system's settings, and clicked it opens the script editor, not this app).
        Written down, never what it said."""
        shown = b.get('shown') is True
        with self.lock:
            self.local['notices'] = {'ok': shown, 'at': time.time(), 'app': str(b.get('app') or 'Co Team 3')[:40]}
            self._keep()
        self.note('notice', shown=shown, backup=False)
        return 200, {'ok': True}

    def notice_test(self, b):
        """Its owner wants to see that a notification shows (after switching them on): the Mac app shows one."""
        self._notice('test', '', None)
        return 200, {'ok': True}

    def _notices_off(self):
        """The page's reminder: the last notification did not show, and its owner did not say "do not remind me" since."""
        n = self.local.get('notices') or {}
        if n.get('ok') is not False or (self.local.get('notice_hush') or 0) > n.get('at', 0):
            return None
        return {'app': n.get('app') or 'Co Team 3'}

    def notice_hush(self, b):
        with self.lock:
            self.local['notice_hush'] = time.time()
            self._keep()
        return 200, {'ok': True}

    def notice_settings(self, b):
        """Open the system's notification settings, where its owner switches the app's notifications on."""
        for url in self.NOTICE_SETTINGS:
            try:
                if subprocess.run(['/usr/bin/open', url], capture_output=True, timeout=10).returncode == 0:
                    return 200, {'ok': True}
            except (OSError, subprocess.SubprocessError):
                pass
        return 409, {'error': lang.t('打不开系统设置，请自己打开「系统设置」里的「通知」')}

    def set_usage(self, b):
        """{'on': bool}: let how its owner uses Co Team 3 be written down, or not. Said to the relay, which keeps it."""
        on = b.get('on')
        if not isinstance(on, bool):
            return 400, {'error': lang.t('要说清是开还是关')}
        if not self.client:
            return 409, {'error': lang.t('先登录')}
        got = self.client.call('PUT', '/v1/me/usage', {'on': on})
        self._usage_said(got.get('usage', on))
        return 200, {'ok': True, 'usage': self.usage_on()}

    def _say_device(self, team, name=None):
        """Tell the relay that this computer is the one its owner drafts on now (and the name they show). The one
        before stops when it sees the team's list (one account drafts on one computer). web.py: never."""
        self.client.set_device(team, self.local['machine'], name or self.me())

    def _open_box(self):
        self.client = self._client(self.cfg['relay'], self.cfg['token']) if self.logged_in() else None
        self.box = RelayBox(os.path.join(self.dir, 'box'), self.client, self.cfg['team'], self.key()) if self.configured() else None
        self._roster_rev = self._convs_seen = self._team_seen = None

    def _names(self):
        """{who: the name on their card}, to show a name where a file holds an account."""
        return {talk.key(p): p['name'] for p in self._people()}

    def admin(self):
        """Is this person an admin of the team: invites, takes out, sets the team's rules."""
        return (self.guard.everyone().get(self.key()) or {}).get('role') == 'admin'

    def _convs(self):
        return self._team_convs()

    # ---- logging in at the relay ----
    def login_start(self, b):
        """A code is mailed to the address. {'email', 'relay': the address of another relay than the official one (a trial);
        without it, the one used before, else the one COTEAM3_RELAY names, else the official one}."""
        email = str(b.get('email', '')).strip().lower()
        try:
            # 'official': the page shows no address of a company's own relay, so the one used before is not meant either
            url = relaybox.address(str(b.get('relay') or '').strip() or (None if b.get('official') else self.cfg.get('relay')))
        except BoxError:
            return 400, {'error': lang.t('请填服务器地址')}
        try:
            self._client(url).start(email)
        except Refused as e:
            return 400, {'error': said(e)}
        except BoxError as e:
            return 502, {'error': lang.t('连不上中转服务（{url}）：{why}', url=url, why=e)}
        self._pending = {'email': email, 'relay': url}
        return 200, {'ok': True, 'email': email, 'relay': url}

    def login_finish(self, b):
        """The code that was mailed. This computer is then its owner's: in the team they are in already, else in the
        one they were invited to, else in none yet (create_team)."""
        p = self._pending
        if not p:
            return 400, {'error': lang.t('先填邮箱，获取验证码')}
        c = self._client(p['relay'])
        try:
            c.finish(p['email'], str(b.get('code', '')))
            mine = c.me()
        except Refused as e:
            return 400, {'error': said(e)}
        except BoxError as e:
            return 502, {'error': lang.t('连不上中转服务：{why}', why=e)}
        with self.lock:
            self._pending = {}
        return self._signed_in(p['relay'], p['email'], c, mine)

    def connect(self, url, code):
        """The small agent program, put on this computer with a one-time code the page in a browser gave its owner
        (relay/web.py): logged in as them without a code by mail, and in their team. -> (status, what is answered)"""
        c = self._client(url)
        try:
            out = c.call('POST', '/v1/connect', {'code': str(code or '').strip()})
            c.token = out['token']
            mine = c.me()
        except Refused as e:
            return 400, {'error': said(e)}
        except BoxError as e:
            return 502, {'error': lang.t('连不上中转服务：{why}', why=e)}
        return self._signed_in(url, out['email'], c, mine)

    def _signed_in(self, url, email, c, mine):
        """Logged in at the relay as `email` (c holds the login): this computer is then its owner's, in the team they
        are in already, else in the one they were invited to, else in none yet (create_team)."""
        other = self.cfg.get('email') not in (None, '', email)
        with self.lock:
            if other:               # another person on this computer: nothing of the one before is theirs
                for k in ('me', 'team', 'lang'):
                    self.cfg.pop(k, None)
                self.guard.forget_roster()
            self.cfg.update(relay=url, email=email, token=c.token)
            if mine.get('id'):
                self.cfg['uid'] = mine['id']        # who this is at the relay, whatever they log in with
            if isinstance(mine.get('usage'), bool):
                self.cfg['usage'] = mine['usage']
            if lang.known(mine.get('lang')):
                self.cfg['lang'] = mine['lang']
            self.cfg.setdefault('me', label(email))
            self._save('config.json', self.cfg)
            self._mine_seen = mine
        if getattr(self, '_hello_by', None):        # started before anyone was logged in: the relay of this login is told now
            self._hello_thread = threading.Thread(target=self.hello, args=(self._hello_by,), daemon=True)
            self._hello_thread.start()
        teams, asked = [t['id'] for t in mine['teams']], [i['id'] for i in mine['invites']]
        team = self.cfg.get('team') if self.cfg.get('team') in teams else teams[0] if teams else None
        try:
            if team:
                return self._enter(team)
            if asked:
                c.join(asked[0], self.me())
                return self._enter(asked[0])
        except Refused as e:
            return 400, {'error': said(e)}
        except BoxError as e:
            return 200, {'ok': True, 'error': lang.t('已登录，但现在连不上中转服务：{why}', why=e)}
        self._open_box()
        return 200, {'ok': True, 'team': None}

    def _enter(self, team):
        """Into a team on this computer: its keys are said to the relay (so this is the computer the others seal for
        from now on), the team's list is taken, and the agent says it is here."""
        with self.lock:
            if self.cfg.get('team') != team:
                for flag in ('joined', 'removed'):
                    self.local.pop(flag, None)
            self.cfg['team'] = team
            self._save('config.json', self.cfg)
            self._keep()
            self._open_box()
        self._say_device(team)
        self.box.sync()
        if self._look(force=True):
            self._settle()
            self._beat(time.time(), force=True)
        return 200, {'ok': True, 'team': team}

    def create_team(self, b):
        if not self.logged_in():
            return 400, {'error': lang.t('先登录')}
        try:
            view = self.client.create(str(b.get('name', '')).strip()[:80], self.me(), str(b.get('code', '')).strip())
            return self._enter(view['id'])
        except Refused as e:
            return 400, {'error': said(e)}

    def apply_code(self, b):
        """In no team and without an invitation code: ask the relay for one (where a team is started with one only)."""
        if not self.logged_in():
            return 400, {'error': lang.t('先登录')}
        try:
            self.client.apply(str(b.get('mac', '')), str(b.get('people', '')), str(b.get('role', '')), str(b.get('why', ''))[:500], lang.now())
            self._mine_seen, self._mine_at = self.client.me(), time.time()
        except Refused as e:
            return 400, {'error': said(e)}
        return 200, {'ok': True}

    def apply_mail(self, b):
        """The code that is theirs, mailed to them: asked for on a phone, to go on at a computer."""
        if not self.logged_in():
            return 400, {'error': lang.t('先登录')}
        try:
            self.client.apply_mail()
        except Refused as e:
            return 400, {'error': lang.t('已经发过了，去邮箱里找一下') if e.code == 'too_many' else said(e)}
        return 200, {'ok': True}

    def join_team(self, b):
        if not self.logged_in():
            return 400, {'error': lang.t('先登录')}
        try:
            self.client.join(str(b.get('team', '')), self.me())
            return self._enter(str(b.get('team', '')))
        except Refused as e:
            return 400, {'error': said(e)}

    def logout(self, b):
        """This computer is nobody's any more. Its keys and what was said stay in its folder: logging in again as the
        same person brings everything back."""
        if self.client:
            try:
                self.client.call('POST', '/v1/logout')
            except BoxError:
                pass
        with self.lock:
            self.cfg.pop('token', None)
            self._save('config.json', self.cfg)
            self._open_box()
        return 200, {'ok': True}

    def claim(self, b):
        """On a computer that stopped because the team's list names another computer of this person (one account runs
        on one computer: the one that logged in last): be the one again. The other computer stops when it sees the list."""
        self._say_device(self.cfg['team'])
        self.box.sync()
        if self._look(force=True):
            self._beat(time.time(), force=True)
            self.kick()
        return 200, {'ok': True}

    def rename(self, b):
        """Change the name colleagues see. The account stays, so the conversations and the place in everyone's list
        stay too."""
        name = ' '.join(str(b.get('name', '')).split())
        if not name or len(name) > NAME:
            return 400, {'error': lang.t('名字不能是空的，也不要超过 {n} 个字', n=NAME)}
        with self.lock:
            self.cfg['me'] = name
            self._save('config.json', self.cfg)
        if not self.box:
            return 200, {'ok': True}
        try:
            if self._standing() == 'in':
                self._say_device(self.cfg['team'], name)
            self.box.sync()
            self._beat(time.time(), force=True)
        except BoxError as e:
            return 200, {'ok': True, 'error': lang.t('已保存。现在连不上中转服务，连上后同事才会看到新名字：{why}', why=e)}
        return 200, {'ok': True}

    # ---- the team's list ----
    def _look(self, force=False):
        """After a sync: take the team's list when the relay says it changed, do what falls to this computer, and
        -> may it work (the list names this computer for its owner)."""
        if force or self._roster_rev is None or self._roster_rev != self.box.list_rev:
            try:
                view = self.box.roster()
            except Refused as e:
                if not self._shut(e):
                    raise
                return False
            self._roster_rev = view.get('rev')
            me = next((m for m in view.get('members') or [] if m.get('email') == self.cfg.get('email')), None)
            if me and me.get('id') and me['id'] != self.uid() and me['id'] == me.get('slug'):
                self._became(me['id'], view)        # the relay names people by user id now: this computer follows
            mine = next((m for m in view.get('members') or [] if m.get('slug') == self.key()), None)
            if mine and not mine.get('device'):         # in the team, and no computer was ever said for this person
                self._say_device(self.cfg['team'])
                view = self.box.roster()
                self._roster_rev = view.get('rev')
            if self.guard.take_roster(view):
                self._save('rules.json', self.guard.rules())        # for the reader that runs beside the assistant
        if self._standing() != 'in':
            return False
        if not self.local.get('joined') or self.local.get('removed'):
            with self.lock:
                self.local['joined'] = True
                self.local.pop('removed', None)
                self._keep()
        value, files = self._team(), {}
        sealed = self.box.read('team.shared.json')
        if not value and self.admin():
            kept = self._secret('team.json').read()     # what this computer opened last: put again when the file is gone
            if kept:
                value, sealed = kept, None
        # someone joined, left or moved to another computer: sealed again for the list as it is now, by an admin
        if value and self.admin() and not self.guard.team_covers(sealed):
            files['team.shared.json'] = self.guard.seal_team(self.key(), value)
        if files:
            self.box.save(files, 'what the team shares, put again')
        return True

    def _shut(self, e):
        """The relay said no for good: this person was taken out of the team, or this computer's login no longer
        holds. Nothing more happens here until its owner does something about it. -> was it one of the two."""
        code = getattr(e, 'code', '')
        if code == 'not_member':
            with self.lock:
                self.guard.forget_roster()
                self.local['removed'] = True
                self._keep()
        elif code == 'login':
            with self.lock:
                self.cfg.pop('token', None)
                self._save('config.json', self.cfg)
                self._open_box()
        return code in ('not_member', 'login')

    def roster_view(self):
        """Who is in the team, for everyone; who is invited, for its admins."""
        mine, now = self.key(), time.time()
        cards = {talk.key(p): p for p in self._people() if p.get('seen')}
        out = {'admin': self.admin(), 'team': self.guard.last.get('name', ''), 'rules': self.guard.rules(),
               'plan': self.guard.last.get('plan') or '', 'seats': self.guard.last.get('seats'), 'used': self.guard.last.get('used'),
               'members': [{'slug': who, 'id': m['id'], 'email': m.get('email') or m['id'],
                            'name': (cards.get(who) or {}).get('name') or m.get('name') or label(m.get('email') or m['id']),
                            'role': m.get('role', 'member'), 'me': who == mine, 'joined': m.get('joined', 0),
                            'device': bool(m.get('device')),        # has logged in on a computer
                            'seen': (cards.get(who) or {}).get('seen', 0), 'online': now - (cards.get(who) or {}).get('seen', 0) < HERE,
                            'version': (cards.get(who) or {}).get('version', '')}
                           for who, m in sorted(self.guard.everyone().items(), key=lambda x: x[1].get('joined', 0))]}
        if self.admin():
            out['invites'] = [{'id': i.get('email', ''), 'by': i.get('by', ''), 'at': i.get('at', 0)} for i in self.guard.last.get('invites') or []]
        return out

    def _admin_did(self, act):
        """Something only an admin does at the relay, and the list as it is afterwards."""
        if not self.admin():
            return 403, {'error': SAID['not_admin']}
        try:
            out = act() or {}
            self.box.sync()
            self._look(force=True)
        except Refused as e:
            return (403 if e.code == 'not_admin' else 409), {'error': said(e)}
        return 200, dict(out, ok=True)

    def invite(self, b):
        """{'emails': [...]} or {'text': addresses with anything between them}. They get a mail, and are in the team
        as soon as they log in with that address."""
        emails = b.get('emails') if isinstance(b.get('emails'), list) else re.split(r'[\s,;，；、]+', str(b.get('text', '')))
        emails = [e.strip().lower() for e in emails if isinstance(e, str) and e.strip()]
        if not emails:
            return 400, {'error': lang.t('先填同事的邮箱')}
        return self._admin_did(lambda: self.client.invite(self.cfg['team'], emails))

    def uninvite(self, b):
        who = str(b.get('id', '')).strip().lower()
        return self._admin_did(lambda: self.client.call('DELETE', '/v1/teams/%s/invites/%s' % (self.cfg['team'], who)))

    def set_role(self, b):
        """{'id': a member's address, 'role': 'admin' | 'member'}"""
        return self._admin_did(lambda: self.client.set_role(self.cfg['team'], str(b.get('id', '')).lower(), str(b.get('role', ''))))

    def remove(self, b):
        """Take someone out of the team: they read and write nothing more, and nothing new is sealed for them. What
        their computer already opened (old conversations, the shared token) it still has: `change` names what the
        team shares, which should now be changed where it comes from."""
        who = str(b.get('id', '')).strip().lower()
        if who in (self.uid(), self.cfg.get('email')):
            return 400, {'error': lang.t('不能移出自己。要离开团队，先把另一位成员设成管理员')}
        shared = self._team()
        change = [lang.t(name) for key, name in (('notion_token', lang.N_('Notion 的集成密钥')), ('google_client', lang.N_('Google 的 OAuth 客户端文件'))) if shared.get(key)]
        return self._admin_did(lambda: dict(self.client.remove(self.cfg['team'], who) or {}, change=change))

    def set_rules(self, b):
        """{'banned_kinds': the kinds of sources no agent of the team may look in}"""
        rules = {'banned_kinds': [k for k in b.get('banned_kinds') or [] if k in tools.RULES]}
        return self._admin_did(lambda: {'rules': self.client.set_rules(self.cfg['team'], rules)})

    # ---- which tool writes the drafts ----
    TRY = '这是一次连通测试，不需要查任何资料。只回复两个字：收到'       # zh-only: said to the tool, never shown
    TRIED_FOR = 86400           # a tool that wrote is tried again after a day
    TRY_AGAIN = 60              # one that did not: whenever the page is opened, but not more often than this

    def _ready(self, tool):
        """Can this tool write a draft here: installed, and, when it was tried (_try_tools) or wrote a draft, it wrote;
        until it was tried, not known to be signed out (models.status, as the last look at the tools found it)."""
        if tool not in models.TOOLS or not models.exe(tool):
            return False
        tried = self._tried.get(tool)
        if tried:
            return bool(tried.get('ok'))
        seen = next((t for t in self._tools_seen or [] if t.get('tool') == tool), None)
        return not seen or seen.get('ready', True)

    def tool(self):
        """The tool whose session writes the drafts: the one its owner chose, else the first one that can, until the
        chosen one can again; '' when none can (then nothing is written: there is no draft without a session)."""
        t = self.local.get('tool')
        if self._ready(t):
            return t
        return next((x for x in models.TOOLS if self._ready(x)), '')

    def tool_model(self, tool):
        return self.local['models'].get(tool, '')

    @staticmethod
    def _why(text):
        """What the tool itself said when it wrote nothing: its last line that says something, cut short."""
        # a draft's note (agent.py), in whichever language it was written: the tool's own words are inside
        said = None
        for note in [NO_DRAFT] + [lang.table(c).get(NO_DRAFT, '') for c in lang.LANGS if c != 'zh']:
            if '{why}' in note:
                said = said or re.search(re.escape(note).replace(re.escape('{why}'), '(.*)'), text or '', re.S)
        lines = [x.strip() for x in (said.group(1) if said else text or '').splitlines() if x.strip()]
        last = lines[-1] if lines else lang.t('没有拿到结果')
        # a log line: its time, level and where in the program it came from say nothing to its owner
        last = re.sub(r'^\d{4}-\d\d-\d\dT[\d:.]+Z?\s+(?:ERROR|WARN(?:ING)?|INFO|DEBUG)\s+(?:[\w:.\-]+:\s+)?', '', last)
        return last[:200]

    def _tried_now(self, tool, ok, why=''):
        with self.lock:
            self._tried[tool] = {'ok': bool(ok), 'why': '' if ok else self._why(why), 'at': time.time(), 'model': self.tool_model(tool)}
            self._save('tool-check.json', self._tried)

    def _went(self, tool, out):
        """A draft was tried with this tool: it counts as a try. One that wrote nothing is moved to "one step missing",
        with why, until it is tried again and writes."""
        if out.get('text'):
            self._tried_now(tool, True)
        elif out.get('note'):
            self._tried_now(tool, False, out['note'])

    def _due(self, tool, now):
        tried = self._tried.get(tool)
        if not tried or tried.get('model', '') != self.tool_model(tool):
            return True
        return now - tried.get('at', 0) > (self.TRIED_FOR if tried.get('ok') else self.TRY_AGAIN)

    def _try_tools(self, only=None, now=None):
        """Try the tools behind the page: each one installed and not known to be signed out is asked one short thing,
        the way a draft is written (read-only, with the model its owner chose for it), so "it can be used" means it
        writes. only: try this one now, whatever was found before."""
        now = now or time.time()
        for x in self._tools_seen or []:
            t = x.get('tool')
            if not x.get('installed') or x.get('signed_in') is False or t in self._trying:
                continue
            if (only and t != only) or (not only and not self._due(t, now)):
                continue
            self._trying.add(t)

            def go(t=t):
                try:
                    cwd = os.path.join(self.dir, 'sessions', '_check', t, 'workspace')      # left out of the materials, like every session
                    os.makedirs(cwd, exist_ok=True)
                    log = os.path.join(self.work, 'check-%s.log' % t)
                    os.makedirs(self.work, exist_ok=True)
                    reader = self._reader()
                    r = agent._turn(t, self.tool_model(t), self.TRY, cwd,
                                    runner.server_args(self.dir, self.data_home(), log, vault=self._vault_name()),
                                    [x['name'] for x in reader.tools()], self.home, '')
                    self._tried_now(t, bool(r.get('text')), r.get('error') or '')
                except Exception as e:
                    self._tried_now(t, False, str(e))
                finally:
                    self._trying.discard(t)
            self.aside(go)

    def _tools(self):
        """Every tool, with how it stands here and the models it offers (models.catalogue), and what this program knows
        besides: it is being tried (trying), it was tried and wrote nothing (failed: what it said), it is being
        installed (installing), its install failed (install_error). The tools themselves are asked, which can take a
        moment, so it is looked up behind the page and kept for ten minutes; until the first answer only what can be
        told at once is there."""
        if time.time() - self._tools_at > 600 and not self._tools_busy:
            self._tools_busy = True

            def go():
                try:
                    self._tools_seen, self._tools_at = models.catalogue(self.home), time.time()
                except Exception:
                    self._tools_at = time.time() - 540          # asked again in a minute
                finally:
                    self._tools_busy = False
            self.aside(go)
        seen = self._tools_seen or [dict(models.INFO[t], tool=t, installed=bool(models.exe(t)), ready=bool(models.exe(t)), signed_in=None,
                                         account='', version='', path=models.exe(t), sign_in=models.SIGN_IN[t], install=models.INFO[t]['install'],
                                         default='', models=[], via='') for t in models.TOOLS]
        out = []
        for x in seen:
            t, i = x['tool'], self._installing.get(x['tool']) or {}
            if t == 'claude' and x.get('installed') and not x.get('via'):
                x = dict(x, models=models.claude_models())     # found out behind the page since the tools were looked at
            tried = self._tried.get(t) if x.get('installed') else None
            failed = tried.get('why') or lang.t('没有拿到结果') if tried and not tried.get('ok') else ''
            out.append(dict(models.shown(x), ready=bool(x.get('installed')) and (bool(tried['ok']) if tried else bool(x.get('ready'))),
                            failed=failed, trying=t in self._trying,
                            installing=bool(i) and not i.get('error'), install_error=i.get('error', '')))
        return out

    def look_at_tools(self, b):
        """The page with the drafting tools was opened, or its owner says they signed in (again): the tools are looked
        at now, not up to ten minutes later, so one that was just installed or signed in to is there at once; then the
        ones that are due are tried behind the page. again with a tool: that one is tried now."""
        try:
            self._tools_seen, self._tools_at = models.catalogue(self.home), time.time()
        except Exception:
            pass
        self._try_tools(only=str(b.get('tool', '')) if b.get('again') and b.get('tool') else None)
        return 200, {'ok': True, 'tools': self._tools(), 'tool': self.tool()}

    def install_tool(self, b):
        """Run the maker's own installer of a tool (models.can_install: the command its owner was shown), behind the page.
        When it ends the tools are looked at again; when it fails, the last lines it printed are kept to be shown."""
        tool = str(b.get('tool', ''))
        if tool not in models.TOOLS:
            return 400, {'error': lang.t('没有这个工具')}
        if models.exe(tool):
            return 200, {'ok': True, 'installed': True}
        cmd = models.can_install(tool)
        if not cmd:
            return 409, {'error': lang.t('这个工具没法在这里一键安装，请按官网的说明安装')}
        with self.lock:
            if self._installing.get(tool) and not self._installing[tool].get('error'):
                return 200, {'ok': True, 'installing': True}
            self._installing[tool] = {'at': time.time()}

        def go():
            error = ''
            try:
                r = subprocess.run(['/bin/bash', '-c', cmd], capture_output=True, text=True, timeout=INSTALL_WAIT, stdin=subprocess.DEVNULL,
                                   start_new_session=True, cwd=self.home if os.path.isdir(self.home) else None, env=dict(os.environ, HOME=self.home, CI='1', NONINTERACTIVE='1'))
                said = models.ANSI.sub('', (r.stdout or '') + (r.stderr or '')).strip().splitlines()
                if r.returncode != 0:
                    error = '\n'.join(said[-4:]) or lang.t('安装没有成功（退出码 {status}）', status=r.returncode)
            except subprocess.TimeoutExpired:
                error = lang.t('安装超过 {n} 分钟没有完成', n=INSTALL_WAIT // 60)
            except OSError as e:
                error = str(e)
            os.environ['PATH'] = models.wider_path(os.environ.get('PATH', ''), '', self.home)    # where it may have put itself
            if not error and not models.exe(tool):
                error = lang.t('安装命令跑完了，但还是没有找到 {tool}。可能要重新打开 Co Team 3。', tool=models.LABEL[tool])
            with self.lock:
                if error:
                    self._installing[tool] = {'at': time.time(), 'error': error[-600:]}
                else:
                    self._installing.pop(tool, None)
            try:
                self._tools_seen, self._tools_at = models.catalogue(self.home), time.time()
            except Exception:
                pass
        self.aside(go)
        return 200, {'ok': True, 'installing': True}

    def login_tool(self, b):
        """Open the Terminal with the tool's own sign-in command in it: a small script in the work folder that the
        system opens with the Terminal (no permission to control the Terminal is needed for that). Its owner signs in
        there, then comes back and says so (look_at_tools, again)."""
        tool = str(b.get('tool', ''))
        if tool not in models.TOOLS:
            return 400, {'error': lang.t('没有这个工具')}
        path = models.exe(tool)
        if not path:
            return 409, {'error': lang.t('这台电脑上还没有装 {tool}', tool=models.LABEL[tool])}
        i = models.INFO[tool]
        cmd = ' '.join([shlex.quote(path)] + i['login'].split()[1:])
        script = os.path.join(self.work, 'login-%s.command' % tool)
        os.makedirs(self.work, exist_ok=True)
        with open(script, 'w', encoding='utf-8') as f:
            f.write('#!/bin/bash\nclear\necho %s\necho\n%s\necho\necho %s\n' % (
                shlex.quote(lang.t('登录 {tool}：{then}', tool=i['label'], then=lang.t(i['then']) if i['then'] else lang.t('按提示操作'))), cmd,
                shlex.quote(lang.t('登录好后回到 Co Team 3，点「我登录好了」。这个窗口可以关掉。'))))
        os.chmod(script, 0o700)
        try:
            subprocess.run(['/usr/bin/open', '-a', 'Terminal', script], timeout=20, check=True, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            return 500, {'error': lang.t('没能打开「终端」。请自己打开「终端」，输入 {command} 回车。', command=i['login'])}
        return 200, {'ok': True}

    def set_tool(self, b):
        """Its owner chose the tool that writes the drafts (the page offers only the ones that can). -> ready: it writes now."""
        tool, model = str(b.get('tool', '')), str(b.get('model', ''))[:120]
        if tool not in models.TOOLS:
            return 400, {'error': lang.t('没有这个工具')}
        with self.lock:
            changed = self.local.get('tool') != tool
            self.local['tool'] = tool
            self.local['models'][tool] = model
            self._keep()
        if changed:
            self.note('set_tool', tool=tool)
        return 200, {'ok': True, 'ready': self._ready(tool)}

    def log_view(self):
        """What happened to the team, newest first: who made it, who was invited, joined, was taken out or made an
        admin, when the rules changed. For every member; the relay keeps it."""
        if not self.configured():
            return 400, {'error': lang.t('还没有加入团队')}
        names = {k: m.get('name') or label(m.get('email') or m['id']) for m in self.guard.members().values() for k in (m['id'], m.get('email'))}
        show = lambda who: names.get(who) or (label(who) if '@' in (who or '') else {'operator': lang.t('中转服务的运维')}.get(who, who or ''))
        return 200, {'log': [{'at': r.get('at', 0), 'what': r.get('what', ''), 'by': show(r.get('by')), 'whom': show(r.get('whom')),
                              'detail': r.get('detail', '')} for r in self.client.history(self.cfg['team'])]}

    def quick_key(self):
        """The keys that bring up the quick question window, as the Mac app registers them ('' = none)."""
        key = self.local.get('quick_key')
        return key if key in [k for k, _ in QUICK_KEYS] else QUICK_KEYS[0][0]

    def set_quick_key(self, b):
        key = str(b.get('key', ''))
        if key not in [k for k, _ in QUICK_KEYS]:
            return 400, {'error': lang.t('只能从列出的几组快捷键里选')}
        with self.lock:
            self.local['quick_key'] = key
            self._keep()
        return 200, {'ok': True}

    def confirm_first(self):
        """Does an answer wait for its owner's confirmation before it is sent? It does unless they switched that off
        on this computer; then a draft the agent is sure of is sent as it is (_hold says what still waits)."""
        return self.local.get('confirm') is not False

    def set_confirm_first(self, b):
        """{'on': false}: answers no longer wait for me. Colleagues see it on this agent's card before they ask."""
        on = b.get('on')
        if not isinstance(on, bool):            # nothing but a plain yes or no: a request that lost what it said must
            return 400, {'error': lang.t('要说清是开还是关')}       # not switch the confirming off
        with self.lock:
            changed = self.confirm_first() != on
            self.local['confirm'] = on
            self._keep()
        if changed:
            self.note('set_confirm', on=on)
        self._beat_quietly()
        return 200, {'ok': True}

    def unsaid(self):
        """What its owner does not say to colleagues, one a line: the default (agent.default_unsaid, in the language
        they read the app in) until they saved their own (also when they had none of it yet: it holds for everyone at
        once). '' when they cleared it."""
        v = self.local.get('unsaid')
        return agent.default_unsaid() if not isinstance(v, str) else v

    def set_unsaid(self, b):
        """{'text': ...}: what my agent does not write in a reply. The same as the default is kept as the default (so
        a better default reaches them later); empty is allowed: then nothing is kept out."""
        text = b.get('text')
        if not isinstance(text, str):
            return 400, {'error': lang.t('要写清不说的事，可以是空的')}
        text = '\n'.join(line.rstrip() for line in text.strip().splitlines())
        if len(text) > UNSAID_MAX:
            return 400, {'error': lang.t('太长了，最多 {n} 个字', n=UNSAID_MAX)}
        with self.lock:
            if agent.is_default_unsaid(text):
                self.local.pop('unsaid', None)
            else:
                self.local['unsaid'] = text
            self._keep()
        return 200, {'ok': True, 'unsaid': self.unsaid()}

    def set_about(self, b):
        """{'with': colleague, 'text': ...}: what its owner wants their agent to know about this colleague. Kept on
        this computer only (sessions.Kept), never sent: the colleague does not see it. Empty: forgotten."""
        who = self._who(b.get('with', ''))
        if not who or who == self.key() or who not in self.guard.members():
            return 400, {'error': lang.t('要选一位团队里的同事')}
        return 200, {'ok': True, 'about': self.kept.set_about(who, str(b.get('text', '')))}

    def seen(self, b):
        """{'with': colleague}: its owner opened the conversation with them, and with it the answers that were sent
        to them without its owner. The colleague's line on the page no longer says there are some."""
        who = self._who(b.get('with', ''))
        with self.lock:
            if self.local['unseen'].pop(who, None) is not None:
                self._keep()
        return 200, {'ok': True}

    def _unseen(self, convs, mine):
        """colleague -> how many answers to them were sent without their owner and not looked at yet. One that was
        deleted since is not counted, and is forgotten."""
        there = {a['id'] for c in convs if talk.slug(c['to']) == mine for a in talk.alive(c['answers']) if a.get('auto')}
        with self.lock:
            kept = {who: [i for i in ids if i in there] for who, ids in self.local['unseen'].items()}
            kept = {who: ids for who, ids in kept.items() if ids}
            if kept != self.local['unseen']:
                self.local['unseen'] = kept
                self._keep()
            return {who: len(ids) for who, ids in kept.items()}

    def guide(self, convs, mine):
        """The first steps, for someone who has just logged in: ask yourself once and confirm the draft (the whole
        round, seen from both sides, with nobody else needed), then bring in a colleague. A step that was done stays
        done, also when the conversation it was done in is cleared. -> {'show', 'ask', 'confirm', 'third', 'admin',
        'draft': '' | 'working' | 'ready' (of the question to oneself)}"""
        g = self.local.setdefault('guide', {})
        own = [c for c in convs if talk.slug(c['from']) == mine == talk.slug(c['to'])]
        admin = self.admin()
        others = len(self.guard.everyone()) > 1 or bool(self.guard.last.get('invites'))
        now = {'ask': any(c['questions'] for c in own),
               'confirm': any(c['answers'] for c in convs if talk.slug(c['to']) == mine),
               'third': others if admin else any(talk.slug(c['from']) == mine != talk.slug(c['to']) for c in convs)}
        new = [k for k, done in now.items() if done and not g.get(k)]
        if new:
            g.update({k: True for k in new})
            self._keep()
        ids = {c['id'] for c in own}
        ds = [d for d in self.local['drafts'].values() if d.get('conv') in ids]
        return {'show': not g.get('off') and not all(g.get(k) for k in now), 'admin': admin,
                'ask': bool(g.get('ask')), 'confirm': bool(g.get('confirm')), 'third': bool(g.get('third')),
                'draft': 'ready' if any(not d.get('working') for d in ds) else 'working' if ds else ''}

    def set_guide(self, b):
        """{'off': true}: its owner does not want the first steps shown any more."""
        with self.lock:
            self.local.setdefault('guide', {})['off'] = bool(b.get('off'))
            self._keep()
        return 200, {'ok': True}

    # ---- looking for new messages ----
    def tick(self, now):
        """One look: sync, take the team's list, say this agent is here, draft what waits. While a draft is being
        written, only what came in is looked at: its question may have been taken back."""
        if not self.box:
            return
        if not self.working.acquire(blocking=False):
            try:
                self.box.sync()
            except BoxError as e:
                self._shut(e)
                return
            self._withdrawn()
            self._answers()
            return
        try:
            try:
                self.box.sync()
                if not self._look():
                    return
                self._settle()
                self._beat(now)
                self._answers()
            except BoxError as e:
                self._shut(e)
                return
            self._send_usage(now)
            self._work(now)
        finally:
            self.working.release()

    # ---- what its owner should be told (the Mac app shows it in the menu bar and as notifications) ----
    def _notice(self, kind, who, peer, **more):
        """kind: 'draft' a draft waits for its owner, 'manual' a question does and no draft could be written,
        'answer' a question of theirs was answered (answer: how, 'auto' when nobody confirmed it), 'auto' a draft
        was sent as the answer without its owner, 'test' its owner asked to see one. who: the other person's name; peer:
        who to open on the page."""
        with self.lock:
            self._event_n += 1
            self._events = (self._events + [dict(more, id=self._event_n, kind=kind, who=who, peer=peer, at=time.time())])[-50:]

    def _answers(self):
        """Answers to its owner's questions that were not there at the last look are told of. The first look on a
        computer tells of none: everything that is there then is old."""
        mine, there = self.key(), {}
        for c in self._convs():
            if talk.slug(c['from']) == mine and talk.slug(c['to']) != mine:
                for a in talk.alive(c['answers']):
                    there[a['id']] = (c, a)
        known = self.local.get('answers_seen')
        if known is not None:
            names = self._names()
            for aid in sorted(set(there) - set(known)):
                c, a = there[aid]
                how = a.get('kind', 'answered')
                self._notice('answer', self._shown(c['to'], names), talk.slug(c['to']),
                             answer='auto' if how == 'answered' and a.get('auto') else how)
        if known is None or set(there) != set(known):
            with self.lock:
                self.local['answers_seen'] = sorted(there)[-2000:]
                self._keep()

    def badge(self, after=0):
        """For the Mac app, asked every few seconds: how many answers wait for its owner, and what happened since the
        event numbered `after`. Cheap: nothing is looked up that the page's state looks up."""
        if not self.logged_in():
            return {'stage': 'login', 'need': 0, 'events': [], 'last': self._event_n}
        if not self.cfg.get('team'):
            return {'stage': 'team', 'need': 0, 'events': [], 'last': self._event_n}
        if self._standing() != 'in':
            return {'stage': 'out', 'need': 0, 'events': [], 'last': self._event_n}
        mine, need = self.key(), 0
        with self.lock:
            for c in self._convs():
                if talk.slug(c['to']) == mine:
                    wait = {q['id'] for q in talk.pending(c)}
                    need += len([d for d in self.local['drafts'].values() if d.get('conv') == c['id'] and not d.get('working')
                                 and set(d.get('covers', [])) & wait])
            return {'stage': 'in', 'need': need, 'events': [e for e in self._events if e['id'] > after], 'last': self._event_n}

    def run(self):
        """Until stop(): look, then wait at the relay until something changes there (a question arrives when it is
        asked, not a minute later), at most as long as the next look is due anyway."""
        while not self._stop.is_set():
            try:
                self.tick(time.time())
            except Exception:           # one look that went wrong must not end all the looks after it
                pass
            box = self.box
            try:
                if not box or not box.wait(self.interval if self.interval < 25 else 25):
                    self._stop.wait(5 if not box else 0)
            except BoxError:
                self._stop.wait(10)

    def start(self):
        threading.Thread(target=self._in_lang(self.run), daemon=True).start()
        threading.Thread(target=self._in_lang(self._browsers), daemon=True).start()

    # ---- a browser of its owner's asks this computer for its drafts (relay/web.py) ----
    @staticmethod
    def _allowed_here(text):
        """Ask its owner on this computer, with the system's own dialog. No answer within two minutes is a no."""
        if sys.platform != 'darwin':
            return False
        no, yes = lang.t('不允许'), lang.t('允许')        # the buttons in its owner's language: given as arguments, never in the script's text
        script = ['-e', 'on run argv', '-e', 'display dialog (item 1 of argv) buttons {item 2 of argv, item 3 of argv} default button (item 2 of argv) '
                  'with title "Co Team 3" giving up after 120', '-e', 'end run']
        try:
            out = subprocess.run(['/usr/bin/osascript'] + script + [text, no, yes], capture_output=True, text=True, timeout=140)
        except (OSError, subprocess.SubprocessError):
            return False
        return out.returncode == 0 and 'button returned:' + yes in out.stdout and 'gave up:true' not in out.stdout

    @staticmethod
    def _tell_here(text):
        """Say something to its owner on this computer, with the system's own dialog (one button; gone after two minutes)."""
        if sys.platform != 'darwin':
            return
        script = ['-e', 'on run argv', '-e', 'display dialog (item 1 of argv) buttons {item 2 of argv} default button 1 '
                  'with title "Co Team 3" giving up after 120', '-e', 'end run']
        try:
            subprocess.run(['/usr/bin/osascript'] + script + [text, lang.t('好')], capture_output=True, timeout=140)
        except (OSError, subprocess.SubprocessError):
            pass

    def _wider(self, what, b):
        """What a browser asks that lets the agent read more, answer without its owner, or say more: the question its
        owner is asked on this computer, in words they read. '' for anything else (it narrows, or changes nothing of that)."""
        reader, sep = self._reader(), '、' if lang.now() == 'zh' else ', '
        called = lambda k: next((s['label'] for s in reader.sources() if s['name'] == k), None) or \
            (lang.t('自己添加的其他系统') if k == connections.KIND else k)
        if what == 'reads' and b.get('on') is True and not reader.on(str(b.get('name', ''))):
            return lang.t('网页上要让你的 Agent 能查「{kind}」。是你本人在操作吗？', kind=called(str(b.get('name', ''))))
        if what == 'local-dirs':
            now = readers.LocalDocs({'config': self.cfg, 'home': self.data_home()}).roots()
            new = [d for d in (str(x).strip() for x in b.get('dirs') or []) if d and os.path.realpath(os.path.expanduser(d)) not in now]
            if new or b.get('open'):
                return lang.t('网页上要让你的 Agent 能读这台电脑上的文件夹：{dirs}。是你本人在操作吗？', dirs=sep.join((new or now)[:10]))
        if what == 'confirm-first' and b.get('on') is False and self.confirm_first():
            return lang.t('网页上要关掉「回答发出前由我确认」：之后 Agent 写好的回答会直接发给同事，它拿不准的仍然等你。是你本人在操作吗？')
        if what == 'unsaid' and isinstance(b.get('text'), str):
            kept = {line.strip() for line in b['text'].splitlines() if line.strip()}
            gone = [line.strip() for line in self.unsaid().splitlines() if line.strip() and line.strip() not in kept]
            if gone:
                return lang.t('网页上要从「Agent 回答时不说的事」里删掉：{lines}。删掉后 Agent 的回答可能会说到这些。是你本人在操作吗？',
                              lines=sep.join(gone)[:300])
        if what == 'notion' and str(b.get('token', '')).strip():
            return lang.t('网页上要给你的 Agent 接上一个 Notion 密钥，它就能查这个密钥看得到的 Notion 页面。是你本人在操作吗？')
        if what == 'site-add':
            return lang.t('网页上要给你的 Agent 添加一个系统：{name}，它就能查这个系统里的内容。是你本人在操作吗？',
                          name=str(b.get('name') or b.get('url') or '')[:120])
        if what == 'site-token':
            site = self._site(b)
            return lang.t('网页上要换掉「{name}」的令牌，换上之后 Agent 用新令牌查。是你本人在操作吗？',
                          name=(site or {}).get('name') or (site or {}).get('url') or '') if site else ''
        if what == 'tool' and str(b.get('tool', '')) != (self.local.get('tool') or self.tool()):
            name = dict(models.REGISTRY).get(str(b.get('tool', '')), {}).get('label') or str(b.get('tool', ''))
            return lang.t('网页上要把写草稿的工具换成 {tool}：之后同事的问题和查到的资料都交给它处理。是你本人在操作吗？', tool=name)
        if what == 'team-share':
            return lang.t('网页上要把这台电脑上的 {what} 设置共用给整个团队，团队里每个人的 Agent 都会用它。是你本人在操作吗？',
                          what='Notion' if b.get('what') == 'notion' else 'Google')
        if what == 'rules':
            freed = [k for k in sorted(reader.banned) if k not in (b.get('banned_kinds') or [])]
            if freed:
                return lang.t('网页上要放开团队规则，团队里的 Agent 又能查：{kinds}。是你本人在操作吗？', kinds=sep.join(called(k) for k in freed))
        return ''

    def _browsers(self):
        while not self._stop.is_set():
            if not self._browser_once():
                self._stop.wait(600)            # a relay that does not know of browsers: asked again much later

    def _browser_once(self, wait=25):
        """Wait at the relay for what a browser of this person's asks this computer, and answer it. Only the computer
        the team's list names asks. -> False when the relay has no such thing (an older relay)."""
        if not self.configured() or not self.client or not self.box or self._standing() != 'in':
            self._stop.wait(10)
            return True
        team = self.cfg['team']
        try:
            calls = self.client.call('GET', '/v1/teams/%s/calls?wait=%d' % (team, wait), timeout=20 + wait)['calls']
        except Refused as e:
            if e.status == 404:
                return False
            self._stop.wait(10)
            return True
        except BoxError:
            self._stop.wait(10)
            return True
        for c in calls:
            status, value = self._for_browser(c)
            try:
                self.client.call('POST', '/v1/teams/%s/calls/%s' % (team, c['id']), {'status': status, 'value': value})
            except BoxError:
                pass
        return True

    def _for_browser(self, c):
        """One thing a browser asks, done as this computer's own page would ask it. -> (status, value)"""
        method, what = c.get('method'), c.get('what')
        if not (method == 'GET' and what in BROWSER_READS or method == 'POST' and what not in NOT_FOR_BROWSER):
            return 403, {'error': lang.t('这件事要在装了 Agent 的那台电脑上做')}
        body = c.get('body') if isinstance(c.get('body'), dict) else {}
        if (method, what) == ('POST', 'open-link'):     # the browser opens a link itself: nothing is opened on this computer
            return 403, {'error': lang.t('链接在浏览器里打开就行，不会在那台电脑上打开')}
        if (method, what) == ('POST', 'open-page'):     # likewise: only where the page is, for the browser to open
            c = dict(c, body=dict(body, address_only=True))
        question = self._wider(what, body) if method == 'POST' else ''
        if question:
            if what == 'local-dirs':        # what would be refused anyway is said at once, not after a click on the Mac
                bad = [d for d in (str(x).strip() for x in body.get('dirs') or []) if d and not os.path.isdir(os.path.expanduser(d))]
                if bad:
                    return self.set_local_dirs(body)
            if what == 'reads' and not self._reader().ready(str(body.get('name', '')), live=True)[0]:
                return self.set_reads(body)         # it cannot be read now: said at once, as it would be after the click

            def ask():
                if not self._allowed_here(question):
                    return
                self._via.web = True
                try:
                    out = self.handle(method, what, c.get('query') or {}, body) or (404, {'error': lang.t('没有这个')})
                    if what == 'local-dirs' and out[0] == 200 and body.get('open'):
                        out = self.handle('POST', 'reads', {}, {'name': 'localdocs', 'on': True}) or out
                finally:
                    self._via.web = False
                if out[0] != 200 or out[1].get('error'):
                    self._tell_here(lang.t('没有改成：{why}', why=out[1].get('error') or out[0]))
            self.aside(ask)
            return 200, {'asked_here': True, 'said': lang.t(ASKED_CHANGE)}
        if (method, what) == ('POST', 'tool-install'):
            # a program is put on this computer: its owner says so here, not only someone who has their login. The
            # question may wait a while for them; the browser is answered at once, and sees the install in the list
            body = c.get('body') or {}
            name = dict(models.REGISTRY).get(str(body.get('tool', '')), {}).get('label') or str(body.get('tool', ''))

            def ask():
                if self._allowed_here(lang.t('网页上要在这台电脑上安装起草工具 {tool}。是你本人在操作吗？', tool=name)):
                    self.install_tool(body)
            self.aside(ask)
            return 200, {'ok': True, 'said': lang.t(ASKED_HERE)}
        self._via.web = True            # what is written down of it says it was done in a browser
        try:
            out = self.handle(method, what, c.get('query') or {}, c.get('body') or {}) or (404, {'error': lang.t('没有这个')})
        finally:
            self._via.web = False
        return out[0], out[1]

    def stop(self):
        self._stop.set()

    def _beat(self, now, force=False):
        if self._standing() == 'in' and (force or now - self.local.get('beat', 0) > HEARTBEAT):
            load = self._load_now()
            card = {'id': self.uid(), 'name': self.me(), 'slug': self.key(), 'seen': int(now), 'version': __version__,
                    'machine': self.local['machine'],
                    'load': load,               # questions on hand: colleagues wait once there are LIMIT (_full)
                    'load_at': now,             # when, to the fraction: 'seen' is whole seconds (_on_hand)
                    'auto': not self.confirm_first(),       # said before anyone asks: are answers sent without their owner
                    # each kind as tools.SOURCES has it: a teammate's core says it in their language
                    'reads': [x.get('named', x['label']) for x in self._reader().sources() if x['on'] and x['ok']]}
            self.box.put_presence(card['slug'], self.guard.card(card))          # signed by this computer
            self.local['beat'], self.local['load_said'] = now, load
            self._keep()

    # ---- the page ----
    def handle(self, method, path, query, body, heard=''):
        """-> (status, what is answered), or None for something this does not know. `heard`: the language the window
        that asks reads (its Accept-Language)."""
        body = body if isinstance(body, dict) else {}
        lang.within(self)
        self._heard(heard)
        try:
            if method == 'GET' and path == 'state':
                d = self.state()
                d.update(lang=self.lang(), lang_chosen=self.chosen_lang())       # the page says its words in that language
                self._looked, self._waits = time.time(), any(c.get('waiting') for c in d.get('incoming', []) + d.get('asked', []))
                if (query or {}).get('w') == 'mac':
                    self._in_window = self._looked
                return 200, d
            if method == 'GET' and path == 'thread':
                return self.thread_view((query or {}).get('with', ''))
            if method == 'GET' and path == 'conv':
                return self.conv_view((query or {}).get('id', ''))
            if method == 'GET' and path == 'log':
                return self.log_view()
            if method == 'GET' and path == 'diagnostics':
                return self.diagnostics_view()
            if method == 'GET' and path == 'badge':
                self.watched = time.time()          # a window of the Mac app tells its owner (run.py --notify does not)
                return 200, dict(self.badge(int((query or {}).get('after') or 0)), quick_key=self.quick_key(), lang=self.lang())
            if method == 'POST' and path not in OPEN and (not self.configured() or self._standing() != 'in'):
                return 409, {'error': lang.t('这台电脑现在不在团队里：还没有登录、还没有加入团队，或者你的账号已在另一台电脑上启用')}
            if method == 'POST':
                fn = {'login-start': self.login_start, 'login-finish': self.login_finish, 'logout': self.logout,
                      'create-team': self.create_team, 'join-team': self.join_team, 'claim': self.claim, 'name': self.rename,
                      'apply': self.apply_code, 'apply-mail': self.apply_mail,
                      'invite': self.invite, 'uninvite': self.uninvite, 'role': self.set_role, 'remove': self.remove, 'rules': self.set_rules,
                      'ask': self.ask, 'follow': self.follow, 'draft': self.edit_draft, 'confirm': self.confirm, 'about': self.set_about,
                      'revise': self.revise, 'again': self.again, 'hide': self.hide, 'delete': self.delete,
                      'reads': self.set_reads, 'local-dirs': self.set_local_dirs, 'tool': self.set_tool, 'tools-check': self.look_at_tools,
                      'tool-install': self.install_tool, 'tool-login': self.login_tool,
                      'guide': self.set_guide, 'quick-key': self.set_quick_key, 'confirm-first': self.set_confirm_first, 'unsaid': self.set_unsaid, 'seen': self.seen, 'usage': self.set_usage, 'lang': self.set_lang, 'diagnostics': self.send_diagnostics,
                      'notice-said': self.notice_said, 'notice-hush': self.notice_hush, 'notice-settings': self.notice_settings, 'notice-test': self.notice_test,
                      'notion': self.set_notion, 'google-start': self.google_start, 'google-finish': self.google_finish,
                      'google-forget': self.google_forget, 'team-share': self.team_share, 'team-google-file': self.team_google_file,
                      'notion-start': self.notion_start, 'notion-finish': self.notion_finish,
                      'site-add': self.site_add, 'open-page': self.open_page, 'open-link': self.open_link, 'site-token': self.site_token, 'site-check': self.site_check, 'site-delete': self.site_delete}.get(path)
                if fn:
                    return fn(body)
        except Refused as e:
            return (401 if e.code == 'login' else 409), {'error': said(e)}
        except BoxError as e:
            return 502, {'error': lang.t('连不上中转服务：{why}', why=e)}
        except NotInTeam:
            return 409, {'error': lang.t('对方现在不在团队里，或者还没有在自己的电脑上登录过，发不过去')}
        return None

    def state(self):
        now = time.time()
        if not self.logged_in():
            # 'official': there is a server to log in at without being told one (the official one, or the one a trial names)
            official = relaybox.OFFICIAL or os.environ.get('COTEAM3_RELAY') or ''
            relay = self._pending.get('relay') or self.cfg.get('relay', '')
            # 'own': this computer was last at a relay that is not the official one (a company's own): its address is shown
            return {'stage': 'login', 'official': bool(official), 'relay': relay, 'own': bool(relay and relay != official.rstrip('/')),
                    'email': self._pending.get('email') or self.cfg.get('email', ''), 'sent': bool(self._pending)}
        if not self.cfg.get('team'):
            # started again while logged in and in no team; or waiting for an invitation code, which comes on a later day
            waits = (self._mine_seen.get('apply') or {}).get('state') == 'waiting'
            if ('need_code' not in self._mine_seen and now - self._mine_at > 15) or (waits and now - self._mine_at > 60):
                self._mine_at = now
                try:
                    self._mine_seen = self.client.me()
                except BoxError:
                    pass
            # 'apply': where this person is with an invitation code of their own (None: this relay gives none to who asks)
            return {'stage': 'team', 'me': self.me(), 'id': self.cfg.get('email', ''), 'relay': self.cfg['relay'],
                    'invites': self._mine_seen.get('invites') or [], 'need_code': bool(self._mine_seen.get('need_code')),
                    'signup': self._mine_seen.get('signup') or '', 'apply': self._mine_seen.get('apply') or None}
        self._settle()
        st, mine = self._standing(), self.key()
        if st != 'in':          # the team's list does not name this computer: nothing happens here until it does
            return {'stage': 'out', 'elsewhere': st == 'other', 'removed': bool(self.local.get('removed')),
                    'taken': (self.guard.members().get(mine) or {}).get('at', 0),
                    'me': self.me(), 'id': self.cfg.get('email', ''), 'relay': self.cfg['relay'], 'now': now, 'synced': self.box.synced, 'error': self.box.error, 'update': self.box.refused == 'old_app',
                    'download': self.box.refused_more.get('download') or ''}
        ppl = [dict(p, me=talk.key(p) == mine, online=now - p.get('seen', 0) < HERE) for p in self._people()]
        incoming, asked = [], []        # only what this person takes part in
        with self.lock:
            convs = self._convs()
            first = self.guide(convs, mine)
            for c in convs:
                s, frm, to = talk.summary(c), talk.slug(c['from']), talk.slug(c['to'])
                if to == mine:
                    wait = {q['id'] for q in talk.pending(c)}
                    ds = [(qid, d) for qid, d in self.local['drafts'].items() if d.get('conv') == c['id'] and set(d.get('covers', [])) & wait]
                    ready = [(qid, d) for qid, d in ds if not d.get('working')]
                    incoming.append(dict(s, draft='ready' if ready else 'working' if ds else '', ready=len(ready),
                                         unsure=sum(len(d.get('unsure', [])) for _, d in ready),
                                         hits=sum(len(self.local['hits'].get(qid, [])) for qid, _ in ready),
                                         # no draft could be written: the answer is its owner's to write
                                         manual=any(not (d.get('text') or '').strip() for _, d in ready)))
                if frm == mine:
                    asked.append(s)
            unseen = self._unseen(convs, mine) if self.box.synced else {}       # before the first sync nothing is known
        tool, reader = self.tool(), self._reader()
        cards = self._colleagues(ppl)
        twice = {n for n in [p['name'] for p in cards] if [p['name'] for p in cards].count(n) > 1}     # one label, two people
        return {'stage': 'in', 'colleagues': [dict(self._colleague(p, incoming, asked, mine, unseen.get(talk.key(p), 0)), same=p['name'] in twice) for p in cards],
                'id': self.cfg.get('email', ''), 'me': self.me(), 'relay': self.cfg['relay'], 'now': now, 'synced': self.box.synced, 'error': self.box.error, 'update': self.box.refused == 'old_app', 'download': self.box.refused_more.get('download') or '',
                'unsent': self.box.unsent, 'usage': self.usage_on(), 'notices_off': self._notices_off(), 'people': ppl, 'incoming': incoming, 'asked': asked,
                'need': sum(c['ready'] for c in incoming if c.get('waiting')),      # drafts that wait for the owner
                'tool': tool, 'tool_model': self.tool_model(tool),
                # what its owner chose: it may not be installed or signed in yet, and then `tool` writes the drafts
                'tool_chosen': self.local.get('tool') if self.local.get('tool') in models.TOOLS else tool,
                'tools': self._tools(),
                'readers': reader.sources(), 'local_dirs': readers.LocalDocs({'config': self.cfg, 'home': self.data_home()}).roots(),
                'google': dict(reader.google.status(), callback=google.CALLBACK),
                'shared': self.team_view(), 'roster': self.roster_view(), 'admin': self.admin(),
                'notion': self._notion().way(), 'site_kinds': connections.presets(), 'guide': first, 'confirm': self.confirm_first(),
                'unsaid': self.unsaid(), 'unsaid_default': agent.default_unsaid(),
                'quick_key': self.quick_key(), 'quick_keys': [{'key': k, 'label': lang.t(name)} for k, name in QUICK_KEYS],
                'keychain': self._kept is not None,
                # the newest Mac app, as the relay said (the page says when the app it is shown in is older)
                'latest_app': dict(self.latest['app'], url=self.latest['url'] + self.latest['app'].get('path', ''))
                if isinstance(self.latest.get('app'), dict) and self.latest.get('url') else None}

    def team_view(self):
        """For the settings page: of the two things the team can share, does this computer have one, and is it shared.
        Only an admin puts them there, so for everyone else there is nothing to offer ('local')."""
        mine, team = (self._mine() if self.admin() else {}), self._team()
        there = {'google': team.get('google_client'), 'notion': team.get('notion_token')}
        out = {k: {'local': k in mine, 'shared': bool(there[k]), 'same': k in mine and there[k] == mine[k]} for k in there}
        out['google']['kind'] = google.kind_of(there['google'])          # 'web': members cannot connect with it
        return out

    def team_share(self, b):
        """Put this computer's Google client information or a Notion token into what the team shares, sealed for the
        computers the team's list names. They then have it; neither the relay nor anyone else can read it."""
        if not self.admin():
            return 403, {'error': lang.t('只有管理员可以放团队共用的设置')}
        what, mine = str(b.get('what', '')), self._mine()
        token = str(b.get('token', '')).strip() if what == 'notion' else ''
        if len(token) > 400 or any(c.isspace() for c in token):
            return 400, {'error': lang.t('密钥里不应该有空格或换行')}
        if what not in ('google', 'notion') or (what not in mine and not token):
            return 400, {'error': lang.t('这台电脑上没有这一样')}
        self.box.sync()
        self._look()
        value = dict(self._team())
        value['google_client' if what == 'google' else 'notion_token'] = token or mine[what]
        sent = self.box.save({'team.shared.json': self.guard.seal_team(self.key(), value)}, 'team settings: %s' % what)
        self._team()                    # opened here at once: the page's next look already reads with it
        if token:                       # one small read, to say at once whether it works (as for one's own token)
            try:
                readers.Notion({'home': self.data_home(), 'state_root': '', 'config': {'notion_token': token}, 'team': {}}).call('search', {'page_size': 1})
            except Exception as e:
                return 200, {'ok': True, 'sent': sent, 'error': lang.t('已放进团队共用的设置，但用它读 Notion 没有成功：{why}', why=str(e)[:120])}
            self._switch('notion', True)                 # typed in here and it reads: that is switching it on
        return 200, {'ok': True, 'sent': sent}

    # ---- connections the owner makes on the settings page ----
    def set_notion(self, b):
        """The Notion token typed on the settings page ('' takes its owner's own connection away, a token or the
        account). Kept on this computer only (notion_mcp.Own)."""
        token = str(b.get('token', '')).strip()
        if len(token) > 400 or any(c.isspace() for c in token):
            return 400, {'error': lang.t('密钥里不应该有空格或换行')}
        if token:                       # one small read first: a token that does not read is not kept
            try:
                readers.Notion({'home': self.data_home(), 'state_root': '', 'config': {'notion_token': token}, 'team': {}}).call('search', {'page_size': 1})
            except Exception as e:
                return 200, {'ok': False, 'error': lang.t('没有连上：用这个密钥读 Notion 没有成功（{why}）。没有保存。', why=str(e)[:120])}
            self._notion().keep_token(token)             # instead of the account, if that was how it was connected
            self._switch('notion', True)                 # typed in and it reads: that is switching it on
        else:
            self._notion().forget()
            if not self._reader().ready('notion')[0]:
                self._switch('notion', False)            # taken away, and no shared credential on this computer either
        self._beat_quietly()
        return 200, {'ok': True}

    def _began(self, state, what):
        """Keep what a connection started in the browser needs when the browser comes back (in a file: the app may be
        restarted while its owner is on the other site's page)."""
        with self.lock:
            began = {k: v for k, v in self._load('oauth.json').items() if isinstance(v, dict) and time.time() - v.get('at', 0) < OAUTH_WAIT}
            began[state] = dict(what, at=time.time())
            self._save('oauth.json', began)

    def _came_back(self, state):
        with self.lock:
            began = self._load('oauth.json')
            mine = began.pop(str(state or ''), None)
            self._save('oauth.json', began)               # used once
        return mine if isinstance(mine, dict) and time.time() - mine.get('at', 0) < OAUTH_WAIT else {}

    def notion_start(self, b):
        """Connect Notion with its owner's account: the address of Notion's consent page (notion_mcp.py)."""
        origin = str(b.get('origin', '')).rstrip('/')
        if not origin.startswith(('http://127.0.0.1', 'http://localhost')):
            return 400, {'error': lang.t('只能从本机打开的页面连接')}
        state = notion_mcp.MARK + uuid.uuid4().hex
        try:
            url, keep = self._notion().start(origin, state)
        except notion_mcp.NotionError as e:
            return 502, {'error': str(e)}
        self._began(state, dict(keep, origin=origin))
        return 200, {'ok': True, 'url': url}

    def notion_finish(self, q):
        """Notion sent the browser back to this program's page with a code ({'state', 'code'} or {'state', 'error'})."""
        mine = self._came_back(q.get('state'))
        if not mine.get('verifier'):
            return 400, {'error': lang.t('这次授权已经过期，请再点一次「{button}」', button=lang.t('用 Notion 账号授权'))}
        if q.get('error') or not q.get('code'):
            return 400, {'error': lang.t('Notion 没有同意：{why}', why=q.get('error') or lang.t('没有返回授权码'))}
        try:
            workspace = self._notion().finish(str(q['code']), mine)
        except notion_mcp.NotionError as e:
            return 502, {'error': str(e)}
        try:                    # one small search, to say at once whether it reads
            notion_mcp.Session(self._notion()).search('a')
        except notion_mcp.NotionError as e:
            return 200, {'ok': True, 'error': lang.t('已授权，但用它查 Notion 没有成功：{why}', why=str(e)[:160])}
        self._switch('notion', True)
        self._beat_quietly()
        return 200, {'ok': True, 'message': lang.t('已连接 Notion（{workspace} 的工作区）。{more}', workspace=workspace, more=lang.t(OPENED)) if workspace else
                     lang.t('已连接 Notion。{more}', more=lang.t(OPENED))}

    # ---- the systems its owner adds (connections.py) ----
    def _sites(self):
        return [x for x in self.cfg.get('sites') or [] if isinstance(x, dict) and x.get('id')]

    def _keep_sites(self, sites):
        with self.lock:
            self.cfg['sites'] = sites
            self._save('config.json', self.cfg)

    def _site_secret(self, sid):
        return keychain.Doc(self.dir, 'site-%s.json' % sid, self._vault_name())

    def site_add(self, b):
        """Add a system: what the page sent is checked by reading its check address once with the token; only what
        reads is kept. It is switched on at once."""
        token = str(b.get('token', '')).strip()
        if not token or len(token) > 4000 or any(c.isspace() for c in token):
            return 400, {'error': lang.t('要粘贴令牌（令牌里不应该有空格或换行）')}
        try:
            site = connections.tidy(b)
            site['id'] = uuid.uuid4().hex[:8]
            who = connections.check(site, token)
        except connections.SiteError as e:
            return 200, {'ok': False, 'error': lang.t('没有通过检查：{why}。没有保存。', why=e)}
        site.update(account=who, at=time.time())
        self._site_secret(site['id']).write({'token': token})
        self._keep_sites(self._sites() + [site])
        self._switch(connections.PREFIX + site['id'], True)
        self._beat_quietly()
        return 200, {'ok': True, 'message': lang.t('已连上{name}（账号 {who}），{more}', name=site['name'], who=who, more=lang.t(OPENED)) if who else
                     lang.t('已连上{name}，{more}', name=site['name'], more=lang.t(OPENED))}

    def _site(self, b):
        sid = str(b.get('id', ''))
        return next((x for x in self._sites() if x['id'] == sid), None)

    def site_token(self, b):
        """A new token for a system that was added: kept only when it reads."""
        site, token = self._site(b), str(b.get('token', '')).strip()
        if not site:
            return 404, {'error': lang.t('没有这个连接')}
        if not token or len(token) > 4000 or any(c.isspace() for c in token):
            return 400, {'error': lang.t('要粘贴新的令牌（令牌里不应该有空格或换行）')}
        try:
            who = connections.check(site, token)
        except connections.SiteError as e:
            return 200, {'ok': False, 'error': lang.t('新令牌没有通过检查：{why}。还在用原来的。', why=e)}
        self._site_secret(site['id']).write({'token': token})
        self._keep_sites([dict(x, account=who or x.get('account', ''), at=time.time()) if x['id'] == site['id'] else x for x in self._sites()])
        self._switch(connections.PREFIX + site['id'], True)
        self._beat_quietly()
        return 200, {'ok': True, 'message': lang.t('已换好令牌，{name}这一类能查了。', name=site['name'])}

    def site_check(self, b):
        """Read the check address once with the token that is kept."""
        site = self._site(b)
        if not site:
            return 404, {'error': lang.t('没有这个连接')}
        doc = self._site_secret(site['id'])
        kept = doc.read()
        try:
            who = connections.check(site, kept.get('token', ''))
        except connections.SiteError as e:
            if e.status in (401, 403):
                doc.write(dict(kept, broken=time.time()))
            return 200, {'ok': False, 'error': lang.t('检查没有通过：{why}', why=e)}
        if kept.get('broken'):
            doc.write({'token': kept.get('token', '')})
        self._keep_sites([dict(x, account=who or x.get('account', ''), at=time.time()) if x['id'] == site['id'] else x for x in self._sites()])
        return 200, {'ok': True, 'message': lang.t('检查过了，能读。')}

    def open_page(self, b):
        """Open, in its owner's browser, the page of a system where its token is made (connections.PRESETS)."""
        kind, url = str(b.get('kind', '')), str(b.get('url', ''))
        where = google.CONSOLE.get(kind[len('google-'):], '') if kind.startswith('google-') else connections.preset(kind, url).get('where_url', '')
        if '{base}' in where:
            try:
                where = where.replace('{base}', connections.base(kind, url))
            except connections.SiteError:
                return 400, {'error': lang.t('先填网址')}
        if not where.startswith('https://') and not where.startswith('http://'):
            return 400, {'error': lang.t('这一种没有固定的页面')}
        if b.get('address_only'):          # a page in a browser opens it itself, where its owner is
            return 200, {'ok': True, 'url': where}
        try:
            subprocess.run(['/usr/bin/open', where], timeout=10, check=True, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            return 200, {'ok': False, 'error': lang.t('没能打开浏览器。地址是：{url}', url=where)}
        return 200, {'ok': True}

    def open_link(self, b):
        """Open a link of a message in its owner's browser: the window itself goes nowhere but the app's own page.
        Only an address on the web (http, https), whole and on one line."""
        url = str(b.get('url', '')).strip()
        if len(url) > 2000 or not re.match(r'^https?://[^\s/?#]+[^\s]*$', url):
            return 400, {'error': lang.t('这不是一个网址')}
        try:
            subprocess.run(['/usr/bin/open', url], timeout=10, check=True, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            return 200, {'ok': False, 'error': lang.t('没能打开浏览器。地址是：{url}', url=url)}
        return 200, {'ok': True}

    def site_delete(self, b):
        site = self._site(b)
        if not site:
            return 404, {'error': lang.t('没有这个连接')}
        self._site_secret(site['id']).write({})
        self._keep_sites([x for x in self._sites() if x['id'] != site['id']])
        with self.lock:
            self.local['reads'].pop(connections.PREFIX + site['id'], None)
            self._keep()
        self._beat_quietly()
        return 200, {'ok': True, 'message': lang.t('已删除{name}，令牌也从这台电脑上删掉了。', name=site['name'])}

    def google_start(self, b):
        origin = str(b.get('origin', '')).rstrip('/')
        if not origin.startswith(('http://127.0.0.1', 'http://localhost')):
            return 400, {'error': lang.t('只能从本机打开的页面连接')}
        service, state = str(b.get('service', '')), google.MARK + uuid.uuid4().hex
        if service not in google.SERVICES:
            return 400, {'error': lang.t('没有这一项')}
        with self.lock:                 # kept in a file: the monitor may be restarted while its owner is on Google's page
            began = {k: v for k, v in self._load('oauth.json').items() if isinstance(v, dict) and time.time() - v.get('at', 0) < OAUTH_WAIT}
            began[state] = {'origin': origin, 'service': service, 'at': time.time()}
            self._save('oauth.json', began)
        try:
            return 200, {'ok': True, 'url': self._reader().google.start(origin, state, service)}
        except google.GoogleError as e:
            return 400, {'error': str(e)}

    def google_finish(self, q):
        """Google sent the browser back to the monitor's page with a code; the plugin's script on that page hands it
        over here ({'state', 'code'} or {'state', 'error'}). The state is the one this computer made up when the
        connection was started, so nothing else can finish a connection."""
        with self.lock:
            began = self._load('oauth.json')
            mine = began.pop(str(q.get('state', '')), None)
            self._save('oauth.json', began)               # used once
        mine = mine if isinstance(mine, dict) and time.time() - mine.get('at', 0) < OAUTH_WAIT else {}
        origin, service = mine.get('origin', ''), mine.get('service', '')
        if not origin:
            return 400, {'error': lang.t('这次连接已经过期，请再点一次连接')}
        if q.get('error') == 'access_denied':
            return 400, {'error': lang.t('没有连上：在 Google 的页面上没有点「继续」或「允许」。要是 Google 说「已屏蔽访问」，多半是你的邮箱还没被管理员加进团队 Google 连接的测试用户。')}
        if q.get('error') or not q.get('code'):
            return 400, {'error': lang.t('Google 没有同意：{why}', why=q.get('error', lang.t('没有返回授权码')))}
        try:
            email = self._reader().google.finish(origin, str(q['code']), service)
        except google.GoogleError as e:
            return 502, {'error': str(e)}
        self._switch(service, True)
        self._beat_quietly()
        return 200, {'ok': True, 'service': service,
                     'message': lang.t('已连接{what}（{who}），只有读取的权限。{more}', what=lang.t(CRED_LABELS[service]), who=email or lang.t('账号##没有邮箱时'), more=lang.t(OPENED))}

    def google_forget(self, b):
        if str(b.get('service', '')) not in google.SERVICES:
            return 400, {'error': lang.t('没有这一项')}
        self._reader().google.forget(str(b['service']))
        self._switch(str(b['service']), False)
        self._beat_quietly()
        return 200, {'ok': True}

    def _send_quietly(self):
        """What its owner just wrote into a conversation (a question, an answer, a deletion) is committed on this
        computer; getting it to the shared repository is a fetch and a push, seconds, and the click is answered before
        that: the page shows the message at once. Several clicks in a row make one more sync after the one that runs.
        What cannot be sent now stays committed and goes out with the next look (tick), and the page says so
        (box.error, box.unsent)."""
        with self.lock:
            if self._sending:
                self._send_again = True
                return
            self._sending = True

        def go():
            done = False
            try:
                while True:
                    try:
                        self.box.sync()
                    except BoxError:
                        pass
                    with self.lock:
                        if not self._send_again:        # said under the lock: a click after this starts its own sync
                            self._sending, done = False, True
                            return
                        self._send_again = False
            finally:
                if not done:                            # something unforeseen: the next click must not wait for ever
                    with self.lock:
                        self._sending = self._send_again = False
        self.aside(go)

    def _beat_quietly(self):
        """Teammates see what this agent can look in now. Not waited for: it is a push to the shared repository, a
        second or more, and the click that changed something (a switch, a connection) is answered before that.
        Several clicks in a row make one push after the one that runs, with what holds then: never an older card
        over a newer one."""
        with self.lock:
            if self._beating:
                self._beat_again = True
                return
            self._beating = True

        def go():
            done = False
            try:
                while True:
                    if self.configured():
                        try:
                            self._beat(time.time(), force=True)
                        except BoxError:
                            pass
                    with self.lock:
                        if not self._beat_again:        # said under the lock: a click after this starts its own push
                            self._beating, done = False, True
                            return
                        self._beat_again = False
            finally:
                if not done:                            # something unforeseen: the next click must not wait for ever
                    with self.lock:
                        self._beating = self._beat_again = False
        self.aside(go)
