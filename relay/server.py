"""The relay of Co Team 3: who is in a team, and what its members write to each other.

It does four things. It lets a person in by a code sent to their mail address. It keeps each team's list: who is in
it, who its admins are, its rules, who is invited. It keeps the team's small JSON files (questions, confirmed answers,
how far an agent is, who is here) and tells every member's computer when one changed. And it says who wrote what: a
file's author is the account that was logged in when it was written, not what the file says of itself.

What is kept is encrypted where it is kept (Vault): each team's files with a key of the team's own, and that key with
the relay's key, which is not in the database. So a copy of the database alone says nothing. The relay itself can read
what it keeps; that is what lets a person log in on another computer and find their conversations there. Only the two
people of a conversation are given its files; other members and admins are not.

An admin is a role on an account here, not a key on a computer. So an admin who lost their computer logs in on another
one and is still the admin. Nobody joins a team by themselves: an admin invites each address.

A team is on a plan, which says how many people it may have: `free` (three, unless --free-seats says otherwise) or
`paid`. Who is in and who is invited both take a seat. The relay also counts, day by day, how much it is used: how
many accounts were here, how many questions and answers were written. It counts what it sees without opening
anything: an account, a file's name.

On the relay its author runs, a team is started with an invitation code (--invite-codes): one code, one team, once.
Who was invited into a team by its admin needs none. A relay a company runs for itself asks for no code unless told to.

Whoever runs the relay has a page for it at /admin (when --admins names who may use it): invitation codes, the teams
and accounts, how far the teams got, how the relay is. That page, like the commands below, opens nothing that is
kept: it shows counts and times, never what anybody wrote.

`python3 relay/server.py` runs it, with one SQLite file for everything. It needs the `cryptography` package (for
AES-256-GCM); with --dev, to try it on one computer, it does without. Whoever runs it looks after it with the same
command: --teams, --set-plan, --set-admin, --delete-team, --stats, --backup."""
import argparse
import base64
import calendar
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import smtplib
import sqlite3
import sys
import threading
import time
import traceback
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

VERSION = '0.4.0'
IDS_APP = '0.2.0'            # the first app that names people by their user id: older ones cannot read what is kept here
# An app says the protocol it understands (X-Coteam3-Protocol); that, not its version, says whether it can talk to this
# relay. Its versions began again at 0.0.1 when it was first given out, below the 0.1.x of before user ids. An app that
# says no protocol is one from before it was said, known by its version (min_app, IDS_APP)
PROTOCOL = 2
ID_LETTERS = 'abcdefghijkmnpqrstuvwxyz23456789'      # a user id: 'u' and ten of these (no 0/o, 1/l, that are taken for each other)
EMAIL = re.compile(r'^[a-z0-9._%+-]{1,64}@[a-z0-9-]+(?:\.[a-z0-9-]+)+$')
S = r'[a-z0-9]+(?:-[a-z0-9]+)*'            # a slug: no two dashes in a row, so '--' can stand between two of them
CONV = re.compile(r'^conv/p-(%s)--(%s)/(meta|s|[qar]-[a-z0-9][a-z0-9._-]{0,60})\.json$' % (S, S))
HERE = re.compile(r'^presence/(%s)\.json$' % S)
SHARED = 'team.shared.json'                 # what the team shares (a Notion token, ...), put there by an admin
CODE_LIFE, CODE_TRIES, CODE_GAP = 600, 5, 30
WRONG_DAY = 20                  # wrong codes one address may be given in a day, all its codes together (kept in the database)
WRONG_IP = (60, 3600)           # wrong codes from one place in an hour, whatever the address
WAITERS = 8                     # long waits one account may hold at once (a Mac, its agent program, a browser: three or four)
EVENTS_LIMIT = (240, 3600)      # batches of what was written down, from one account in an hour (one a minute is usual)
CONNECT_LIMIT = (12, 3600)      # codes that connect the small agent program, made for one account in an hour
FILE_MAX, BODY_MAX, PAGE, WAIT_MAX = 256 * 1024, 2 * 1024 * 1024, 500, 25
# how often, at most: (how many, in how many seconds). mail_day: every mail the relay sends in a day, 0 for no limit
# (a mail service's free plan has one; reaching it must not look like the relay is broken)
# mail_new: of those, the most that go to people who are in no team yet (codes to log in with, invitation codes), 0 for
# no share of their own: many asking for a code on one day must not use up what the members of teams log in with
LIMITS = {'ip_codes': (20, 3600), 'ip_codes_day': (60, 86400), 'email_codes': (6, 3600), 'team_invites': (50, 86400), 'mail_day': (0, 86400), 'mail_new': (0, 86400)}
# a plan: how many people a team on it may have, those invited and not in yet counted (None: as many as it likes).
# One team can be given a number of its own (teams.seats). Another plan is another line here
PLANS = {'free': 3, 'paid': None}
# Which way a person used Co Team 3 on a day (active_ends): 'agent' a computer of theirs that runs it talked to the relay
# (the Mac app or the small agent program: on one Mac they share one core, so the relay cannot tell the two apart);
# 'mac' they looked at the Mac app's window (its core says so, X-Coteam3-Window); 'web' they had the page open in a browser
ENDS = ('agent', 'mac', 'web')
# What may be written down of how Co Team 3 is used (events): for each kind, each field it has and the values it may
# take. Never a text: a question, a draft, a name, a path or an address has no field here. An event that is not
# exactly so is not kept, and is counted (meta 'events_dropped'). Kept EVENT_DAYS days
# A field is one of the words listed, or a yes or no (bool), or a whole number of seconds (int, 0 to SECONDS_MAX).
TOOLS = ('claude', 'codex', 'cursor', 'qwen', 'opencode', 'dsh', 'grok', 'pi')     # the drafting tools (coteam3/models.py)
READS = ('calendar', 'claude', 'codex', 'cursor', 'gmail', 'localdocs', 'notion', 'sheets', 'connection')    # coteam3/tools.py; a site added: 'connection'
VIA = ('mac', 'web')                # done in the Mac app (or a page on that computer), or in a browser
EVENTS = {
    'web_open': {'mac': ('none', 'off', 'on')},         # a page in a browser was opened: their Mac is not set up / not on / on
    # in a browser, something only their Mac does was not done: it was not on, or did not answer in time
    'web_mac_fail': {'what': ('revise', 'confirm', 'draft', 'ask', 'follow', 'other'), 'why': ('off', 'timeout')},
    # what a computer's core writes down (sent in a batch: POST /v1/teams/<team>/events)
    'ask': {'to': ('self', 'colleague'), 'more': bool, 'quote': bool, 'via': VIA},          # more: it goes on from an earlier one
    # unsure: how many things the agent was not sure of; held: what became of it (sent by the agent, kept for its owner
    # because of what it was unsure of / wrote nothing / was stopped at / was asked to write again, the question went
    # away, or its owner confirms every answer). Both later than the others (EVENTS_LATER): an older core sends neither
    'draft_done': {'tool': TOOLS + ('none',), 'result': ('ok', 'failed', 'error', 'no_tool'), 'seconds': int, 'again': bool,
                   'unsure': int, 'held': ('sent', 'unsure', 'empty', 'denied', 'redo', 'gone', 'confirm')},
    'notice': {'shown': bool, 'backup': bool},          # a system notification: did it show; when not, was it said another way
    # how: the draft as it was, the draft changed, no draft (its owner wrote it), not answered, to be talked over, sent by the agent.
    # total_s: from the question to the answer; wait_s: from the draft to the answer (0 without one)
    'answer_sent': {'how': ('as_is', 'edited', 'own', 'declined', 'talk', 'auto'), 'total_s': int, 'wait_s': int, 'to_self': bool, 'via': VIA},
    'redo': {'kind': ('rewrite', 'again'), 'via': VIA},  # "write it again" with what to change, or "answer again"
    'set_confirm': {'on': bool},
    'set_tool': {'tool': TOOLS},
    'set_read': {'kind': READS, 'on': bool},
}
EVENTS_LATER = {'draft_done': {'unsure', 'held'}}     # fields an event may come without (they came later)
EVENT_DAYS, SECONDS_MAX, EVENTS_AT_ONCE = 90, 10 ** 8, 100
# A computer that runs Co Team 3 for the first time says so, before anyone logs in on it (POST /v1/hello): a random
# number of its own (no address, no name), its version, and which program started it. Logged in, it says the number with
# its requests (X-Coteam3-Install), and the relay notes whose computer it is: so many downloads, so many opened, so many logged in
INSTALL_ID = re.compile(r'^i[0-9a-f]{16}$')
STARTED_BY = ('app', 'agent', 'other')
HELLO_LIMIT = (30, 3600)                # first starts from one address in an hour, at most
# what a person sends when something is wrong (the app's logs, which they read before sending): kept DIAG_DAYS days
DIAG_MAX, DIAG_NOTE, DIAG_LIMIT, DIAG_DAYS = 200000, 500, (5, 86400), 90
# an invitation code: five of these. No 0 O 1 I L, which are read as one another; typed in either case
CODE_ALPHABET, CODE_LENGTH, CODE_GUESSES = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789', 5, (5, 3600)
# Who has no code asks for one (POST /v1/apply), saying which Mac they have and how many
# will use it. The relay gives a code at once, so many a day, to who has an Apple silicon Mac (the agent runs on nothing
# else). Who found none left gets theirs on a later day, by mail, the earliest first. The others wait for whoever runs
# the relay, and so does everybody when codes are handed out by hand (the page at /admin says which)
APPLY_MACS, APPLY_PEOPLE, APPLY_ROLES = ('as', 'intel', 'none'), ('1', '3', '4'), ('', 'lead', 'member', 'solo')
APPLY_PER_DAY, APPLY_NOTE, APPLY_TEXT = 5, '申请', 500        # the note of the codes given this way: read on the page at /admin
LANGS = ('zh', 'en')                                          # which page someone asked on: written down, to know where they came from
APP_VERSION = re.compile(r'^\d{1,4}(?:\.\d{1,4}){1,3}$')
SESSION_DAYS, ADMIN_HOURS, TEAM_MB = 90, 12, 200
CONNECT_LIFE = 600                          # a code that connects the small agent program lasts ten minutes

SCHEMA = """
create table if not exists codes(email text primary key, hash text, expires real, tries integer, sent real);
create table if not exists sessions(hash text primary key, email text, made real);
create table if not exists teams(id text primary key, name text, made real, by text, rules text, seq integer, rev integer, key text,
    plan text default 'free', seats integer);
create table if not exists members(team text, email text, slug text, name text, role text, joined real,
    device text, device_at real, primary key(team, email), unique(team, slug));
create table if not exists invites(team text, email text, by text, at real, primary key(team, email));
create table if not exists files(team text, path text, body text, by text, seq integer, gone integer, author text, primary key(team, path));
create table if not exists log(n integer primary key autoincrement, team text, at real, by text, what text, whom text, detail text);
create table if not exists usage(day text, team text, what text, n integer, primary key(day, team, what));
create table if not exists active(day text, email text, primary key(day, email));
create table if not exists installs(id text primary key, first real, day text, version text, by text, user text default '', linked real);
create table if not exists diagnostics(n integer primary key autoincrement, at real, email text, version text, note text, body text);
create table if not exists active_ends(day text, email text, kind text, primary key(day, email, kind));
create table if not exists events(n integer primary key autoincrement, at real, day text, user text, team text, client text,
    version text, name text, props text);
create table if not exists accounts(email text primary key, first real, last real, app text default '', off integer default 0);
create table if not exists logins(method text, value text, user text, at real, primary key(method, value));
create table if not exists invite_codes(code text primary key, note text, made real, state text, sent_to text default '', sent_at real,
    used_by text default '', used_at real, team text default '', team_name text default '');
create table if not exists admin_sessions(hash text primary key, email text, made real);
create table if not exists admin_log(n integer primary key autoincrement, at real, by text, what text);
create table if not exists meta(k text primary key, v text);
create table if not exists strikes(key text, day text, n integer, primary key(key, day));
create table if not exists connect_codes(hash text primary key, email text, made real);
create table if not exists asks(email text primary key, at real, mac text, people text, role text default '', why text default '',
    lang text default '', state text, code text default '', sent_at real, how text default '');
"""
# columns that came later: a database from before them gets them when it is opened
LATER = [('accounts', 'id', 'text'), ('teams', 'plan', "text default 'free'"), ('teams', 'seats', 'integer'), ('teams', 'bytes', 'integer'), ('teams', 'code', "text default ''"),
         ('teams', 'first_invite', 'real'), ('teams', 'first_join', 'real'), ('teams', 'first_q', 'real'), ('teams', 'first_a', 'real'),
         ('sessions', 'used', 'real'), ('accounts', 'usage_off', 'integer default 0'), ('accounts', 'lang', "text default ''")]


def app_order(text):
    """Which of two app versions is the newer: the ones tried before it was given out (0.1.x, 0.2.x) are older than
    any of those given out, which began again at 0.0.1."""
    v = version(text) or ()
    return (0 if v[:2] >= (0, 1) else 1,) + v


def version(text):
    """'0.1.10' -> (0, 1, 10): to say which of two versions of the app is the older. Not a version: ()."""
    return tuple(int(x) for x in text.split('.')) if isinstance(text, str) and APP_VERSION.match(text) else ()



class Refuse(Exception):
    """What is said to a request that is not done: an HTTP status and a word the app knows what to say for."""

    def __init__(self, status, code, message='', **more):
        super().__init__(code)
        self.status, self.code, self.message, self.more = status, code, message, more       # more: numbers that go with it


def slug(text):
    s = re.sub(r'[^a-z0-9]+', '-', (text or '').strip().lower()).strip('-')
    return s or 'u' + hashlib.sha1((text or '').encode('utf-8')).hexdigest()[:8]


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def label(email):
    """'mia.lin@example.com' -> 'Mia Lin': the name colleagues see until its owner writes another."""
    return ' '.join(p.capitalize() for p in re.split(r'[._+-]+', email.split('@')[0]) if p) or email


class DevMail:
    """Mail that goes nowhere: kept in `sent` and printed. For tests, and for trying the relay on one computer."""

    def __init__(self, quiet=False):
        self.sent, self.quiet = [], quiet

    def send(self, to, subject, text):
        self.sent.append({'to': to, 'subject': subject, 'text': text})
        if not self.quiet:
            print('[mail to %s] %s\n%s\n' % (to, subject, text), flush=True)


class SmtpMail:
    """Mail through the SMTP server named in the environment: RELAY_SMTP_HOST, _PORT (587), _USER, _PASS, _FROM."""

    def __init__(self, env):
        self.host, self.port = env['RELAY_SMTP_HOST'], int(env.get('RELAY_SMTP_PORT') or 587)
        self.user, self.password = env.get('RELAY_SMTP_USER', ''), env.get('RELAY_SMTP_PASS', '')
        self.sender = env.get('RELAY_SMTP_FROM') or self.user

    def send(self, to, subject, text):
        m = EmailMessage()
        m['From'], m['To'], m['Subject'] = self.sender, to, subject
        m.set_content(text)
        with smtplib.SMTP(self.host, self.port, timeout=20) as s:
            s.starttls()
            if self.user:
                s.login(self.user, self.password)
            s.send_message(m)


def place(ip):
    """Where a request comes from, as the limits count it: an IPv6 address by its /64 (one home, one server, has all of
    it), an IPv4 one as it is."""
    try:
        a = ipaddress.ip_address((ip or '').strip())
    except ValueError:
        return ip or ''
    if a.version == 6 and a.ipv4_mapped:
        return str(a.ipv4_mapped)
    if a.version == 6:
        return str(ipaddress.ip_network('%s/64' % a, strict=False))
    return str(a)


def unlinked(text):
    """Someone's own words (a team's name) in a mail the relay sends: nothing in them reads as a link or an address
    to go to, so the name cannot pass for a message of the relay's ('evil.com' -> 'evil[.]com')."""
    t = re.sub(r'(?i)\b[a-z][a-z0-9+.-]*://', '', text or '')
    return re.sub(r'(?i)\.(?=[a-z]{2,}\b)', '[.]', t).replace('@', '＠')


class Limiter:
    """How often something happened lately. Kept in memory: a relay that was started again has forgotten, which only
    means a limit begins anew."""

    def __init__(self):
        self.seen, self.lock = {}, threading.Lock()

    def allow(self, key, limit, window):
        """-> may it happen once more (then it is counted). limit 0: always."""
        if not limit:
            return True
        now = time.time()
        with self.lock:
            at = [t for t in self.seen.get(key, ()) if now - t < window]
            ok = len(at) < limit
            self.seen[key] = at + [now] if ok else at
            if len(self.seen) > 20000:          # nobody is remembered for ever
                self.seen = {k: v for k, v in self.seen.items() if v and now - v[-1] < 86400}
            return ok

    def full(self, key, limit, window):
        """Did it happen as often as it may already? Asking is not counted."""
        now = time.time()
        with self.lock:
            return bool(limit) and len([t for t in self.seen.get(key, ()) if now - t < window]) >= limit


class Vault:
    """What the relay keeps is encrypted where it is kept, with keys that are not kept beside it.

    AES-256-GCM (the `cryptography` package) when it is installed: 'g1:'. Without it, what Python brings along: a
    SHAKE-256 keystream and an HMAC-SHA256 over the ciphertext and what stands beside it (encrypt, then
    authenticate): 's1:'. `beside` is bound to what is locked (which team, which file): a row moved to another place
    does not open there."""

    def __init__(self):
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            self.aes = AESGCM
        except ImportError:
            self.aes = None

    @staticmethod
    def _part(key, what):
        return hmac.new(key, what, hashlib.sha256).digest()

    def _tag(self, key, nonce, beside, ct):
        return hmac.new(self._part(key, b'mac'), nonce + len(beside).to_bytes(4, 'big') + beside + ct, hashlib.sha256).digest()

    @staticmethod
    def _mix(data, stream):
        return (int.from_bytes(data, 'big') ^ int.from_bytes(stream, 'big')).to_bytes(len(data), 'big') if data else b''

    def lock(self, key, data, beside):
        if self.aes:
            nonce = os.urandom(12)
            return 'g1:' + base64.b64encode(nonce + self.aes(key).encrypt(nonce, data, beside)).decode()
        nonce = os.urandom(16)
        ct = self._mix(data, hashlib.shake_256(self._part(key, b'enc') + nonce).digest(len(data)))
        return 's1:' + base64.b64encode(nonce + ct + self._tag(key, nonce, beside, ct)).decode()

    def open(self, key, text, beside):
        how, _, body = (text or '').partition(':')
        try:
            raw = base64.b64decode(body)
            if how == 'g1' and self.aes:
                return self.aes(key).decrypt(raw[:12], raw[12:], beside)
            if how == 's1' and len(raw) >= 48:
                nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
                if hmac.compare_digest(tag, self._tag(key, nonce, beside, ct)):
                    return self._mix(ct, hashlib.shake_256(self._part(key, b'enc') + nonce).digest(len(ct)))
        except Exception:
            pass
        raise ValueError('cannot be opened: not the key it was locked with, or the package it was locked with is not installed')


class Relay:
    def __init__(self, path, mail, app_url='', code_gap=CODE_GAP, allow_domains=(), key=None, limits=None, ip_header='', free_seats=None,
                 need_code=False, admins=(), team_mb=TEAM_MB, session_days=SESSION_DAYS, min_app='', tz_hours=0, signup_url=''):
        self.mail, self.app_url, self.code_gap = mail, app_url, code_gap
        # signup_url: where someone without an invitation code asks for one (said to the app with need_code; '': nowhere)
        self.signup_url = (signup_url or '').strip()
        # need_code: a team is started with an invitation code only (the official relay; a company's own asks for none)
        self.need_code = bool(need_code)
        # admins: the addresses that may use the page at /admin. None named: there is no such page
        self.admins = {a.strip().lower() for a in admins if a and a.strip()}
        self.team_bytes = int(team_mb or 0) * 1024 * 1024          # what one team may keep here in all (0: as much as it likes)
        self.session_life = int(session_days or 0) * 86400         # a login nobody used for so long is over (0: never)
        # an app older than this is told to update; never older than the first one that knows user ids
        self.min_app = min_app if version(min_app) and version(min_app) >= version(IDS_APP) else IDS_APP
        self.min_protocol = PROTOCOL                       # apps that say an older protocol are told to update (--min-protocol)
        self.tz = float(tz_hours or 0)                             # where a day begins, for all that is counted by the day
        self.path, self.started = path, time.time()
        self.waiting = {}                                          # address -> how many of its computers wait here right now
        self.call_waiters = {}                                     # address -> how many of its Macs wait for what a browser asks
        self.access_log = None                                     # called with one line for a request, when somebody reads them
        self.web = None                                            # the page for a browser (web.py), when this relay serves one
        self.limits, self.often = dict(LIMITS, **(limits or {})), Limiter()
        # free_seats: how many people a team on the free plan may have, when not three (0: as many as it likes)
        self.plans = dict(PLANS) if free_seats is None else dict(PLANS, free=int(free_seats) or None)
        self._seen = ('', {})                               # the accounts that were here today (with which app, which ways), already written down
        self._pruned = ''                                   # the day old events were last let go
        self._linked = set()                                # installs this run has already noted as someone's
        # behind a proxy, every request comes from the proxy: the header it puts the real address in (Fly-Client-IP).
        # Named only when there is such a proxy: anyone can write a header
        self.ip_header = ip_header
        # mail domains named here: nobody else is let in at all (a relay for one company; the official one names none)
        self.allow_domains = {d.strip().lower().lstrip('@') for d in allow_domains if d.strip()}
        self.vault, self.key = Vault(), key or os.urandom(32)       # without a key given: one that lasts as long as this run
        self._keys = {}                                             # each team's own key, opened
        self.lock = threading.RLock()
        self.news = threading.Condition(self.lock)          # woken whenever a team's files or list changed
        # a browser asking its person's Mac (web.py), and the Mac answering: in memory only, never written down
        self.asked = threading.Condition(self.lock)         # woken when a request or an answer arrives
        self.calls, self.replies, self.listening = {}, {}, {}      # (team, address) -> [request]; id -> answer; -> when last here
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for table, column, what in LATER:
            if column not in {c['name'] for c in self.db.execute('pragma table_info(%s)' % table)}:
                self.db.execute('alter table %s add column %s %s' % (table, column, what))
        # accounts from before they were written down: when each was first here is the oldest that is known of it
        self.db.execute('insert or ignore into accounts(email, first, last) select email, min(made), max(made) from sessions group by email')
        self.db.execute('insert or ignore into accounts(email, first, last) select email, min(joined), max(joined) from members group by email')
        for a in self.db.execute('select email from accounts where id is null').fetchall():
            self.account_id(a['email'])
        self._to_ids()

    # ---- who a person is: a user id that never changes, whatever they log in with ----
    def account_id(self, email):
        """The user id of the account an address logs in to; made, with its login, the first time."""
        with self.lock:
            a = self.row('select id from accounts where email=?', email)
            if a and a['id']:
                return a['id']
            while True:
                uid = self._new_id(email)
                if not self.row('select 1 from accounts where id=?', uid):
                    break
            now = time.time()
            self.rows('insert or ignore into accounts(email, first, last) values(?,?,?)', email, now, now)
            self.rows('update accounts set id=? where email=?', uid, email)
            self.rows('insert or ignore into logins(method, value, user, at) values(?,?,?,?)', 'email', email, uid, now)
            return uid

    @staticmethod
    def _new_id(email):
        """A new user id: random, nothing of the address in it."""
        return 'u' + ''.join(secrets.choice(ID_LETTERS) for _ in range(10))

    def email_of(self, team, who):
        """A member named by their user id (as the app names them) or by their address: -> the address."""
        who = (who or '').strip().lower()
        if '@' in who:
            return who
        m = self.row('select email from members where team=? and slug=?', team, who)
        return m['email'] if m else who

    def _to_ids(self):
        """Once, for what was kept before user ids: people were named by their address, made into a slug
        (mia.lin@example.com -> mia-lin-example-com) in the names of files, and by the address itself inside them. Each team's
        files are renamed and written again with user ids, and its list names its members by them."""
        with self.lock:
            if (self.row("select v from meta where k='ids'") or {'v': ''})['v'] == '1':
                return
            mail = {a['email']: a['id'] for a in self.rows('select email, id from accounts')}
            old = {slug(e): i for e, i in mail.items()}
            pair = re.compile(r'^p-(%s)--(%s)$' % (S, S))

            def name(x):            # an address, a slug made of one, or a conversation's name p-<asker>--<asked>
                p = pair.match(x)
                return 'p-%s--%s' % (name(p.group(1)), name(p.group(2))) if p else mail.get(x) or old.get(x) or x

            def swap(v):
                if isinstance(v, dict):
                    return {k: (name(x) if k in ('by', 'from', 'to', 'deleted_by', 'id', 'slug') and isinstance(x, str) else swap(x))
                            for k, x in v.items()}
                return [swap(x) for x in v] if isinstance(v, list) else v

            def renamed(path):
                c, h = CONV.match(path), HERE.match(path)
                if c:
                    return 'conv/p-%s--%s/%s.json' % (name(c.group(1)), name(c.group(2)), c.group(3))
                return 'presence/%s.json' % name(h.group(1)) if h else path
            done = True
            for t in self.rows('select id, seq from teams'):
                team, seq = t['id'], t['seq']
                try:
                    key = self.team_key(team)
                except ValueError:
                    # a team this relay cannot open (not its key, or the package the key was locked with is not here):
                    # nothing of it is touched, not even its list, and it is tried again at the next start
                    done = False
                    continue
                self.db.execute('begin')            # one team at a time, all of it or nothing
                try:
                    for m in self.rows('select email from members where team=?', team):
                        self.rows('update members set slug=? where team=? and email=?', self.account_id(m['email']), team, m['email'])
                    for f in self.rows('select * from files where team=? order by seq', team):
                        path = renamed(f['path'])
                        if f['gone'] or path == f['path'] and not (CONV.match(path) or HERE.match(path) or path == SHARED):
                            if path != f['path']:
                                self.rows('delete from files where team=? and path=?', team, f['path'])
                            continue
                        try:
                            value = swap(json.loads(self.vault.open(key, f['body'], ('%s|%s' % (team, f['path'])).encode('utf-8')).decode('utf-8')))
                        except ValueError:      # this one file does not open with the team's key: nobody can read it anyway
                            continue
                        body = self.vault.lock(key, json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8'), ('%s|%s' % (team, path)).encode('utf-8'))
                        seq += 1
                        self.rows('delete from files where team=? and path=?', team, f['path'])
                        self.rows('insert or replace into files values(?,?,?,?,?,0,?)', team, path, body, f['by'], seq, name(f['author'] or ''))
                    self.rows('update teams set seq=?, rev=rev+1 where id=?', seq, team)
                    self.db.execute('commit')
                except Exception:
                    self.db.execute('rollback')
                    raise
            if not done:
                return
            self.rows("insert or replace into meta values('ids', '1')")

    def team_key(self, team):
        if team not in self._keys:
            kept = self.row('select key from teams where id=?', team)
            self._keys[team] = self.vault.open(self.key, kept['key'], b'team|' + team.encode())
        return self._keys[team]

    def rows(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def row(self, sql, *args):
        found = self.rows(sql, *args)
        return found[0] if found else None

    # ---- logging in ----
    @staticmethod
    def address(text):
        email = (text or '').strip().lower() if isinstance(text, str) else ''
        if not EMAIL.match(email) or len(email) > 200:
            raise Refuse(400, 'bad_email')
        return email

    def send(self, to, subject, text, new=False):
        """One mail, within what the relay may send in a day. new: to someone who is in no team yet; these have a
        share of the day's mails that is smaller than the whole (mail_new). Raises Refuse when it did not go out."""
        with self.lock:
            cap, share = self.limits['mail_day'][0], self.limits['mail_new'][0]
            if cap and self.mailed() >= cap:
                raise Refuse(503, 'mail_busy', 'The relay has sent all the mail it may send today.')
            if new and share and self.mailed('mail_new') >= share:
                raise Refuse(503, 'mail_busy_new', 'Too many people asked today. Come back tomorrow.')
            self.count('', 'mail')          # counted before it goes: two at once do not both take the last one
            self.count('', 'mail_new', 1 if new else 0)
        try:
            self.mail.send(to, subject, text)
        except Exception as e:
            self.count('', 'mail', -1)
            self.count('', 'mail_new', -1 if new else 0)
            raise Refuse(502, 'mail_failed', str(e)[:200]) from None

    def mailed(self, what='mail'):
        """How many mails went out today ('mail_new': to people in no team yet)."""
        return (self.row("select n from usage where day=? and team='' and what=?", self.day(), what) or {'n': 0})['n']

    def inside(self, email):
        """Is this address in a team, or invited into one."""
        return bool(self.row('select 1 from members where email=?', email) or self.row('select 1 from invites where email=?', email))

    def strikes(self, key):
        """How many wrong codes were given today for this (an address, or 'admin|' and one)."""
        return (self.row('select n from strikes where key=? and day=?', key, self.day()) or {'n': 0})['n']

    def strike(self, key):
        self.rows('insert into strikes values(?,?,1) on conflict(key, day) do update set n=n+1', key, self.day())
        self.rows('delete from strikes where day<?', self.day(2))

    def _guessing(self, key, ip):
        """Refuses a code to be tried where too many wrong ones were given: for this address today, or from this place."""
        if self.strikes(key) >= WRONG_DAY:
            raise Refuse(429, 'wrong_today', 'Too many wrong codes for this address today. Try again tomorrow.')
        if ip and self.often.full('wrong|' + ip, *WRONG_IP):
            raise Refuse(429, 'too_many', 'Too many wrong codes. Try again in an hour.')

    def _wrong(self, key, ip):
        self.strike(key)
        if ip:
            self.often.allow('wrong|' + ip, *WRONG_IP)

    def login_start(self, email, ip=''):
        email, now = self.address(email), time.time()
        if self.allow_domains and email.split('@')[1] not in self.allow_domains:
            raise Refuse(403, 'not_allowed', 'This relay is for other mail addresses.')
        with self.lock:
            if (self.row('select off from accounts where email=?', email) or {'off': 0})['off']:
                raise Refuse(403, 'blocked', 'This account was switched off by whoever runs this relay.')
            had = self.row('select sent from codes where email=?', email)
            if had and now - had['sent'] < self.code_gap:
                raise Refuse(429, 'wait', 'A code was sent a moment ago.')
            if self.strikes(email) >= WRONG_DAY:          # no more codes to guess with today
                raise Refuse(429, 'wrong_today', 'Too many wrong codes for this address today. Try again tomorrow.')
            if ip and not self.often.allow('ipday|' + ip, *self.limits['ip_codes_day']):
                raise Refuse(429, 'too_many', 'Too many codes were asked for from here today.')
            # one address, or one place, asking for code after code: someone's inbox is being filled, or codes are guessed
            if ip and not self.often.allow('ip|' + ip, *self.limits['ip_codes']) or not self.often.allow('to|' + email, *self.limits['email_codes']):
                raise Refuse(429, 'too_many', 'Too many codes were asked for. Try again in an hour.')
            code = '%06d' % secrets.randbelow(10 ** 6)
            self.rows('insert or replace into codes values(?,?,?,?,?)', email, digest(email + code), now + CODE_LIFE, 0, now)
        try:
            self.send(email, 'Your Co Team 3 code: %s' % code,
                      'Enter this code in the app to sign in: %s\n\nIt works for 10 minutes. If you did not ask for it, ignore this mail.' % code,
                      new=not self.inside(email))
        except Refuse:
            self.rows('delete from codes where email=?', email)         # no code went out: asking again need not wait
            raise
        return {'sent': True}

    def login_finish(self, email, code, ip=''):
        email, code = self.address(email), re.sub(r'\D', '', str(code or ''))
        with self.lock:
            self._guessing(email, ip)
            had = self.row('select * from codes where email=?', email)
            if not had or had['expires'] < time.time() or had['tries'] >= CODE_TRIES:
                self.rows('delete from codes where email=?', email)
                raise Refuse(400, 'expired', 'Ask for a new code.')
            if not hmac.compare_digest(had['hash'], digest(email + code)):
                self.rows('update codes set tries=tries+1 where email=?', email)
                self._wrong(email, ip)
                raise Refuse(400, 'wrong_code')
            self.rows('delete from codes where email=?', email)
            if (self.row('select off from accounts where email=?', email) or {'off': 0})['off']:
                raise Refuse(403, 'blocked', 'This account was switched off by whoever runs this relay.')
            token, now = secrets.token_urlsafe(32), time.time()
            self.rows('insert into sessions(hash, email, made, used) values(?,?,?,?)', digest(token), email, now, now)
            self.rows('insert or ignore into accounts(email, first, last) values(?,?,?)', email, now, now)
        return {'token': token, 'email': email, 'id': self.account_id(email)}

    def who(self, token):
        """Whose login this is. A login that nobody used for `session_life` is over: a computer that was lost, sold or
        put away does not stay logged in for ever. Used, it goes on (written down once an hour at most)."""
        found = self.row('select email, made, used from sessions where hash=?', digest(token or '')) if token else None
        if not found:
            raise Refuse(401, 'login')
        now, last = time.time(), found['used'] or found['made']
        if self.session_life and now - last > self.session_life:
            self.rows('delete from sessions where hash=?', digest(token))
            raise Refuse(401, 'login', 'This login was not used for a long time. Sign in again.')
        if now - last > 3600:
            self.rows('update sessions set used=? where hash=?', now, digest(token))
        return found['email']

    def logout(self, token):
        self.rows('delete from sessions where hash=?', digest(token or ''))
        return {}

    # ---- teams ----
    def member(self, team, email, admin=False):
        m = self.row('select * from members where team=? and email=?', team, email)
        if not m:
            raise Refuse(403, 'not_member')
        if admin and m['role'] != 'admin':
            raise Refuse(403, 'not_admin')
        return m

    def note(self, team, by, what, whom='', detail=''):
        self.rows('insert into log(team, at, by, what, whom, detail) values(?,?,?,?,?,?)', team, time.time(), by, what, whom, detail)

    def changed(self, team):
        """The team's list or rules are not what they were: every member's computer reads them again."""
        self.rows('update teams set rev=rev+1 where id=?', team)
        self.news.notify_all()

    def _add(self, team, email, role, name):
        s = self.account_id(email)          # the app names a person's files by their user id, never by the address
        self.rows('insert into members values(?,?,?,?,?,?,?,?)', team, email, s, (name or '').strip()[:80] or label(email),
                  role, time.time(), '', 0)

    def me(self, email):
        teams = self.rows('select t.id, t.name, m.role from members m join teams t on t.id=m.team where m.email=? order by t.made', email)
        asked = self.rows('select t.id, t.name, i.by from invites i join teams t on t.id=i.team where i.email=? order by i.at', email)
        return {'email': email, 'id': self.account_id(email), 'teams': [dict(t) for t in teams], 'invites': [dict(i) for i in asked],
                'need_code': self.need_code, 'signup': self.signup_url if self.need_code else '', 'usage': self.usage_on(email), 'lang': self.lang_of(email)}

    def usage_on(self, email):
        """Does this person let how they use Co Team 3 be written down (on unless they switched it off)."""
        a = self.row('select usage_off from accounts where email=?', email)
        return not (a and a['usage_off'])

    def set_usage(self, email, on):
        if not isinstance(on, bool):
            raise Refuse(400, 'bad_usage')
        with self.lock:
            self.rows('update accounts set usage_off=? where email=?', 0 if on else 1, email)
        return {'usage': on}

    # the language its person reads the app in: '' until they choose one, and then
    # the app on each of their computers and browsers follows the window's own language
    LANGS = ('zh', 'en')

    def lang_of(self, email):
        a = self.row('select lang from accounts where email=?', email)
        return a['lang'] if a and a['lang'] in self.LANGS else ''

    def set_lang(self, email, lang):
        if lang not in self.LANGS:
            raise Refuse(400, 'bad_lang')
        with self.lock:
            self.rows('update accounts set lang=? where email=?', lang, email)
        return {'lang': lang}

    @staticmethod
    def code_of(text):
        """What somebody typed as an invitation code, as codes are kept: 'k7m2q ' -> 'K7M2Q'. Not one: ''."""
        code = re.sub(r'[\s-]', '', text).upper() if isinstance(text, str) else ''
        return code if len(code) == CODE_LENGTH and all(c in CODE_ALPHABET for c in code) else ''

    def create(self, email, name, me='', code=None):
        """A new team, its maker the admin. Where codes are asked for (need_code), with an invitation code that was
        not used yet, and then it is used. Codes are short, so guessing is counted: a few wrong ones in an hour and
        this account is not heard on codes for the rest of it, right or wrong."""
        name = (name or '').strip()[:80] if isinstance(name, str) else ''
        if not name:
            raise Refuse(400, 'bad_name')
        with self.lock:
            now, had = time.time(), None
            if self.need_code:
                if not (isinstance(code, str) and code.strip()):
                    raise Refuse(403, 'need_code', 'A team is started with an invitation code here.')
                if self.often.full('guess|' + email, *CODE_GUESSES):
                    raise Refuse(429, 'code_tries', 'Too many wrong codes. Try again in an hour.')
                had = self.row('select * from invite_codes where code=?', self.code_of(code))
                if not had or had['state'] != 'new':
                    self.often.allow('guess|' + email, *CODE_GUESSES)
                    if had and had['state'] == 'used':
                        raise Refuse(409, 'used_code', 'This invitation code was used already.')
                    raise Refuse(403, 'bad_code', 'There is no such invitation code.')
            team = secrets.token_hex(6)
            self.rows('insert into teams(id, name, made, by, rules, seq, rev, key, code) values(?,?,?,?,?,?,?,?,?)', team, name, now, email,
                      '{}', 0, 0, self.vault.lock(self.key, os.urandom(32), b'team|' + team.encode()), had['code'] if had else '')
            self._add(team, email, 'admin', me)
            if had:
                self.rows("update invite_codes set state='used', used_by=?, used_at=?, team=?, team_name=? where code=?", email, now, team, name, had['code'])
            self.note(team, email, 'created')
        return self.view(team, email)

    def room(self, team):
        """-> (the team's plan, how many people it may have (None: as many as it likes), how many seats are taken).
        A seat is taken by whoever is in and by whoever is invited and not in yet."""
        t = self.row('select plan, seats from teams where id=?', team)
        plan = t['plan'] if t['plan'] in self.plans else 'free'
        seats = t['seats'] if t['seats'] is not None else self.plans[plan]
        used = (self.row('select count(*) n from members where team=?', team)['n']
                + self.row('select count(*) n from invites where team=?', team)['n'])
        return plan, seats, used

    def _full(self, plan, seats, used, asked):
        """The refusal for a team that has no room for `asked` more. The numbers go along twice: beside the message,
        and at the head of it (an app that keeps the message only still has them)."""
        left = max(0, seats - used)
        return Refuse(402, 'seats', 'seats=%d used=%d left=%d plan=%s; this team has no room for %d more' % (seats, used, left, plan, asked),
                      plan=plan, seats=seats, used=used, left=left, asked=asked)

    def set_plan(self, team, plan, seats=None):
        """What whoever runs the relay does when a team pays, or stops: `--set-plan TEAM PLAN [--seats N]`. seats: a
        number for this team alone; without one the team has what its plan gives. A team with more people than it
        may have keeps them all, and invites nobody."""
        if plan not in self.plans:
            raise Refuse(400, 'bad_plan', 'The plans are: %s.' % ', '.join(self.plans))
        if seats is not None and not (isinstance(seats, int) and seats > 0):
            raise Refuse(400, 'bad_seats')
        with self.lock:
            if not self.row('select 1 from teams where id=?', team):
                raise Refuse(404, 'no_team')
            self.rows('update teams set plan=?, seats=? where id=?', plan, seats, team)
            self.note(team, 'operator', 'plan', '', plan + (' seats=%d' % seats if seats else ''))
            self.changed(team)
            return dict(zip(('plan', 'seats', 'used'), self.room(team)))

    def view(self, team, email):
        with self.lock:
            mine, t = self.member(team, email), self.row('select * from teams where id=?', team)
            plan, seats, used = self.room(team)
            out = {'id': t['id'], 'name': t['name'], 'rules': json.loads(t['rules'] or '{}'), 'rev': t['rev'],
                   'plan': plan, 'seats': seats, 'used': used,
                   # slug and id: the member's user id, what files are named by and say who wrote them
                   'me': {'email': email, 'slug': mine['slug'], 'id': mine['slug'], 'role': mine['role']},
                   'members': [dict({k: m[k] for k in ('email', 'slug', 'name', 'role', 'joined', 'device', 'device_at')}, id=m['slug'])
                               for m in self.rows('select * from members where team=? order by joined', team)]}
            if mine['role'] == 'admin':
                out['invites'] = [dict(i) for i in self.rows('select email, by, at from invites where team=? order by at', team)]
            return out

    def invite(self, team, by, emails):
        """-> {'invited': the addresses that are invited now, 'unmailed': those of them whose mail did not go out}.
        An invitation holds without its mail: whoever logs in with that address is in. It takes a seat from then on:
        when the team has not room for all who are new here, none is invited ('seats', with the numbers)."""
        if not isinstance(emails, list) or not emails or len(emails) > 100:
            raise Refuse(400, 'bad_emails')
        emails = [self.address(e) for e in emails]
        with self.lock:
            self.member(team, by, admin=True)
            name = self.row('select name from teams where id=?', team)['name']
            fresh = [e for e in dict.fromkeys(emails) if not self.row('select 1 from members where team=? and email=?', team, e)]
            more = [e for e in fresh if not self.row('select 1 from invites where team=? and email=?', team, e)]     # invited again: the same seat
            plan, seats, used = self.room(team)
            if more and seats is not None and used + len(more) > seats:
                raise self._full(plan, seats, used, len(more))         # all of them or none: who got in would be chance
            for e in fresh:
                if not self.often.allow('invites|' + team, *self.limits['team_invites']):
                    raise Refuse(429, 'invites_limit', 'This team has invited as many people as it may in a day.')
                self.rows('insert or replace into invites values(?,?,?,?)', team, e, by, time.time())
                self.note(team, by, 'invited', e)
            if fresh:
                self.rows('update teams set first_invite=? where id=? and first_invite is null', time.time(), team)
            self.changed(team)
        unmailed = []
        for e in fresh:
            if not self.often.allow('invmail|%s|%s' % (team, e), 1, 86400):
                continue            # invited again the same day (taken back and invited again): mailed once already
            try:
                web = getattr(self.web, 'url', '') if self.web else ''
                how = ('Open %s in your browser and sign in with this address: %s\n\nTo have an agent look things up and draft '
                       'your answers on your Mac, install the Mac app%s and sign in with the same address.'
                       % (web, e, ' from ' + self.app_url if self.app_url else '')) if web else \
                      'Install the Mac app%s and sign in with this address: %s' % (' from ' + self.app_url if self.app_url else '', e)
                self.send(e, '%s invited you to %s on Co Team 3' % (label(by), unlinked(name)),
                          '%s (%s) invited you to the team "%s".\n\n%s' % (label(by), by, unlinked(name), how),
                          new=not self.row('select 1 from members where email=?', e))
            except Refuse:
                unmailed.append(e)
        return {'invited': fresh, 'unmailed': unmailed}

    def uninvite(self, team, by, email):
        with self.lock:
            self.member(team, by, admin=True)
            self.rows('delete from invites where team=? and email=?', team, email)
            self.note(team, by, 'uninvited', email)
            self.changed(team)
        return {}

    def join(self, team, email, name=''):
        with self.lock:
            t = self.row('select * from teams where id=?', team)
            if not t:
                raise Refuse(404, 'no_team')
            if not self.row('select 1 from members where team=? and email=?', team, email):
                if not self.row('select 1 from invites where team=? and email=?', team, email):
                    raise Refuse(403, 'not_invited')        # whatever the address: an admin invites each one
                plan, seats, used = self.room(team)         # an invitation has its seat; not in a team that was given fewer since
                if seats is not None and self.row('select count(*) n from members where team=?', team)['n'] >= seats:
                    raise self._full(plan, seats, used, 1)
                self._add(team, email, 'member', name if isinstance(name, str) else '')
                self.rows('delete from invites where team=? and email=?', team, email)
                self.rows('update teams set first_join=? where id=? and first_join is null', time.time(), team)
                self.note(team, email, 'joined')
                self.changed(team)
        return self.view(team, email)

    def _admins(self, team):
        return [m['email'] for m in self.rows("select email from members where team=? and role='admin'", team)]

    def set_role(self, team, by, email, role):
        if role not in ('admin', 'member'):
            raise Refuse(400, 'bad_role')
        with self.lock:
            self.member(team, by, admin=True)
            self.member(team, email)
            if role == 'member' and self._admins(team) == [email]:
                raise Refuse(409, 'last_admin', 'Make someone else an admin first.')
            self.rows('update members set role=? where team=? and email=?', role, team, email)
            self.note(team, by, 'made_' + role, email)
            self.changed(team)
        return {}

    def remove(self, team, by, email):
        """An admin takes someone out, or someone leaves. The last admin cannot go while others are still in."""
        with self.lock:
            actor, target = self.member(team, by), self.member(team, email)
            if by != email and actor['role'] != 'admin':
                raise Refuse(403, 'not_admin')
            others = self.row('select count(*) n from members where team=?', team)['n'] > 1
            if others and self._admins(team) == [email]:
                raise Refuse(409, 'last_admin', 'Make someone else an admin first.')
            self.rows('delete from members where team=? and email=?', team, email)
            self._write(team, by, {}, ['presence/%s.json' % target['slug']])
            self.note(team, by, 'left' if by == email else 'removed', email)
            self.changed(team)
        return {}

    def set_rules(self, team, by, rules):
        if not isinstance(rules, dict):
            raise Refuse(400, 'bad_rules')
        kinds = rules.get('banned_kinds') or []
        if not (isinstance(kinds, list) and all(isinstance(k, str) and re.match(r'^[a-z0-9_-]{1,40}$', k) for k in kinds)):
            raise Refuse(400, 'bad_rules', 'banned_kinds')
        clean = {'banned_kinds': sorted(set(kinds))}
        with self.lock:
            self.member(team, by, admin=True)
            self.rows('update teams set rules=? where id=?', json.dumps(clean), team)
            self.note(team, by, 'rules', '', json.dumps(clean))
            self.changed(team)
        return clean

    def set_device(self, team, email, device, name=None):
        """Which computer this person uses now: the one their agent drafts on. Whoever logs in on another computer
        says so here, and the one before stops when it sees the list."""
        if not isinstance(device, str) or not 0 < len(device) <= 200:
            raise Refuse(400, 'bad_device')
        with self.lock:
            had = self.member(team, email)
            if had['device'] != device:
                self.rows('update members set device=?, device_at=? where team=? and email=?', device, time.time(), team, email)
                self.note(team, email, 'device')
            if isinstance(name, str) and name.strip():
                self.rows('update members set name=? where team=? and email=?', name.strip()[:80], team, email)
            self.changed(team)
        return {}

    def set_name(self, team, email, name):
        """The name this person shows, without saying which computer they use (from a browser: web.py)."""
        name = name.strip()[:80] if isinstance(name, str) else ''
        if not name:
            raise Refuse(400, 'bad_name')
        with self.lock:
            self.member(team, email)
            self.rows('update members set name=? where team=? and email=?', name, team, email)
            self.changed(team)
        return {}

    # ---- a browser asks its person's Mac (web.py) ----
    # The page in a browser may show a draft only the Mac has, and confirm it there. What it asks is handed to that
    # Mac when it next asks for what waits for it (mac_calls), and its answer comes back the same way. Nothing of it
    # is written down: both sides wait here in memory, and whoever is not there in time is not waited for. Only the
    # relay's own process puts a request here (web.py); no route does, so no request comes from anywhere else.
    def mac_ask(self, team, email, method, what, query=None, body=None, wait=8):
        """-> the Mac's answer {'status', 'value'}, or None: no Mac of this person listens now, or it did not answer."""
        cid = secrets.token_hex(12)
        with self.lock:
            if not self.mac_here(team, email):
                return None
            self.calls.setdefault((team, email), []).append({'id': cid, 'method': method, 'what': what, 'query': query or {},
                                                             'body': body or {}, 'at': time.time()})
            self.asked.notify_all()
            until = time.time() + wait
            while cid not in self.replies:
                left = until - time.time()
                if left <= 0:
                    waiting = self.calls.get((team, email), [])
                    self.calls[(team, email)] = [c for c in waiting if c['id'] != cid]
                    self.replies.pop(cid, None)
                    return None
                self.asked.wait(left)
            out = self.replies.pop(cid)
            return {'status': out['status'], 'value': out['value']}

    def mac_here(self, team, email):
        """Does a Mac of this person wait for what a browser asks, now (it asks again at most WAIT_MAX after)."""
        with self.lock:
            return time.time() - self.listening.get((team, email), 0) <= WAIT_MAX + 15

    def mac_calls(self, team, email, wait=0):
        """For the Mac this person drafts on: what a browser of theirs asks it, held back until there is something."""
        until = time.time() + max(0, min(float(wait or 0), WAIT_MAX))
        with self.lock:
            self.member(team, email)
            while True:
                self.listening[(team, email)] = time.time()
                out = self.calls.pop((team, email), [])
                left = until - time.time()
                if out or left <= 0:
                    return {'calls': [{k: c[k] for k in ('id', 'method', 'what', 'query', 'body')} for c in out]}
                if self.call_waiters.get(email, 0) >= WAITERS:
                    raise Refuse(429, 'too_many_waits')
                self.call_waiters[email] = self.call_waiters.get(email, 0) + 1
                try:
                    self.asked.wait(left)
                finally:
                    self.call_waiters[email] -= 1
                    if not self.call_waiters[email]:
                        del self.call_waiters[email]

    def mac_reply(self, team, email, cid, status, value):
        with self.lock:
            self.member(team, email)
            self.listening[(team, email)] = time.time()
            if isinstance(status, int) and cid and cid not in self.replies:
                self.replies[cid] = {'status': status, 'value': value if isinstance(value, dict) else {}}
                self.asked.notify_all()
                stale = time.time() - 60                    # answers nobody took (the browser stopped waiting): not kept
                for k in [k for k, v in self.replies.items() if v.get('_at', time.time()) < stale]:
                    del self.replies[k]
                self.replies[cid]['_at'] = time.time()
        return {}

    # ---- the small agent program on a Mac, connected with a code its owner's browser gave (web.py) ----
    def connect_code(self, email):
        """A one-time code that logs a program in as `email`: shown in the page, put in the command that installs
        the program. Only its digest is kept; it lasts CONNECT_LIFE and is used once."""
        if not self.often.allow('connect|' + email, *CONNECT_LIMIT):
            raise Refuse(429, 'too_often', 'Too many codes were made in an hour.')
        code, now = secrets.token_urlsafe(18), time.time()
        with self.lock:
            self.rows('delete from connect_codes where made<?', now - CONNECT_LIFE)
            self.rows('insert into connect_codes values(?,?,?)', digest(code), email, now)
        return code

    def connect(self, code, ip=''):
        """The program's code, for a login like the one a mailed code gives."""
        if not self.often.allow('ip_codes:' + ip, *self.limits['ip_codes']):
            raise Refuse(429, 'too_many')
        with self.lock:
            found = self.row('select * from connect_codes where hash=?', digest(code or '')) if isinstance(code, str) and code else None
            if found:
                self.rows('delete from connect_codes where hash=?', found['hash'])
            if not found or time.time() - found['made'] > CONNECT_LIFE:
                raise Refuse(400, 'bad_connect_code')
            email = found['email']
            if (self.row('select off from accounts where email=?', email) or {'off': 0})['off']:
                raise Refuse(403, 'blocked', 'This account was switched off by whoever runs this relay.')
            token, now = secrets.token_urlsafe(32), time.time()
            self.rows('insert into sessions(hash, email, made, used) values(?,?,?,?)', digest(token), email, now, now)
        return {'token': token, 'email': email, 'id': self.account_id(email)}

    def history(self, team, email):
        admin = self.member(team, email)['role'] == 'admin'
        ins = {r['email'] for r in self.rows('select email from members where team=?', team)}
        rows = [dict(r) for r in self.rows('select at, by, what, whom, detail from log where team=? order by n desc limit 500', team)]
        for r in rows:          # an address that is not in the team is for its admins only, as the list of who is invited is
            if not admin and r['what'] in ('invited', 'uninvited') and r['whom'] not in ins:
                r['whom'] = label(r['whom'])
        return {'log': rows}

    # ---- the team's files ----
    @staticmethod
    def may(m, path, write):
        """May this member read (or write) the file at `path`? A conversation's files are for its two people only."""
        if not isinstance(path, str) or len(path) > 240 or '..' in path:
            return False
        c = CONV.match(path)
        if c:
            return m['slug'] in c.group(1, 2)          # the two people; never the file's own name
        h = HERE.match(path)
        if h:
            return not write or m['slug'] == h.group(1)
        return path == SHARED and (not write or m['role'] == 'admin')

    def _author(self, team, m, path, value):
        """Who a file is by, or a refusal. A conversation p-<asker>--<asked> is written by its two people, each their
        part: the asker the questions, the asked their answers and how far their agent is. What a file says of its
        writer ('by', 'from') has to be the account that writes it; written over (either of the two may put a mark of
        deletion where a message was), it stays by whom it was. A person is their user id here (members.slug)."""
        email, c = m['slug'], CONV.match(path)
        if not c:
            if HERE.match(path) and not (isinstance(value, dict) and value.get('id') in (None, email)):
                raise Refuse(403, 'not_yours', path)
            return email
        asker, asked, name = c.groups()
        kind = name if name in ('meta', 's') else name[0]
        if not isinstance(value, dict) or value.get('deleted_by') not in (None, email):
            raise Refuse(403, 'not_yours', path)
        had = self.row('select author from files where team=? and path=? and gone=0', team, path)
        if kind == 's' or had is None:
            if m['slug'] != (asker if kind in ('meta', 'q') else asked):
                raise Refuse(403, 'not_yours', path)
            if kind == 'meta' and value.get('from') != email or kind in ('q', 'a', 'r') and value.get('by') != email:
                raise Refuse(403, 'not_yours', path)
            return email
        if kind == 'meta' and m['slug'] != asker or kind in ('q', 'a', 'r') and value.get('by') != had['author']:
            raise Refuse(403, 'not_yours', path)
        if kind in ('q', 'a', 'r') and had['author'] != email and not (value.get('deleted') and value.get('deleted_by') == email):
            raise Refuse(403, 'not_yours', path)        # the other one's message: only a mark of its deletion, by its writer
        return had['author']

    def _write(self, team, by, put, remove):
        """put: {path: (the JSON text, its author)}"""
        t, key = self.row('select seq, bytes from teams where id=?', team), self.team_key(team)
        seq, kept = t['seq'], t['bytes']
        if kept is None:            # a team from before this was counted: counted once, from what it keeps
            kept = self.row('select coalesce(sum(length(body)), 0) n from files where team=?', team)['n']
        size = lambda path: (self.row('select length(body) n from files where team=? and path=?', team, path) or {'n': 0})['n']
        locked = {path: self.vault.lock(key, text.encode('utf-8'), ('%s|%s' % (team, path)).encode('utf-8')) for path, (text, author) in put.items()}
        more = sum(len(body) - size(path) for path, body in locked.items())
        # nothing is written of a batch that does not fit. What makes a team smaller, or no bigger, always fits
        if self.team_bytes and more > 0 and kept + more > self.team_bytes:
            raise Refuse(413, 'team_full', 'This team keeps as much here as it may (%d MB). Delete conversations that are not needed.'
                         % (self.team_bytes // 1048576), kept=kept, limit=self.team_bytes)
        for path, (text, author) in put.items():
            seq += 1
            self.rows('insert or replace into files values(?,?,?,?,?,0,?)', team, path, locked[path], by, seq, author)
        for path in remove:
            if self.row('select 1 from files where team=? and path=? and gone=0', team, path):
                seq, more = seq + 1, more - size(path)
                self.rows("update files set body='', by=?, seq=?, gone=1 where team=? and path=?", by, seq, team, path)
        self.rows('update teams set seq=?, bytes=? where id=?', seq, max(0, kept + more), team)
        self.news.notify_all()
        return seq

    def write(self, team, email, put, remove):
        put, remove = put or {}, remove or []
        if not isinstance(put, dict) or not isinstance(remove, list) or len(put) + len(remove) > 200:
            raise Refuse(400, 'bad_files')
        with self.lock:
            m, texts = self.member(team, email), {}
            for path, value in put.items():
                if not self.may(m, path, True):
                    raise Refuse(403, 'not_yours', str(path)[:120])
                text = json.dumps(value, ensure_ascii=False, sort_keys=True)
                if len(text.encode('utf-8')) > FILE_MAX:
                    raise Refuse(413, 'too_big', path)
                texts[path] = (text, self._author(team, m, path, value))
            for path in remove:
                if not self.may(m, path, True):
                    raise Refuse(403, 'not_yours', str(path)[:120])
            new = [CONV.match(path) for path in texts if not self.row('select 1 from files where team=? and path=?', team, path)]
            seq = self._write(team, email, texts, remove)
            for kind in 'qa':           # a question, an answer: counted when it is first written, whatever becomes of it
                n = sum(1 for c in new if c and c.group(3).startswith(kind + '-'))
                self.count(team, kind, n)
                if n:                   # and when the team's first one was: how far the team got (the page at /admin)
                    self.rows('update teams set first_%s=? where id=? and first_%s is null' % (kind, kind), time.time(), team)
            return {'seq': seq}

    # ---- how much it is used ----
    def day(self, back=0):
        """Today's date, or that of `back` days ago: '2026-12-07'. In UTC, unless the relay was told another place
        (--tz-hours 8: a day begins at midnight in Beijing)."""
        return self.day_of(time.time() - back * 86400)

    def count(self, team, what, n=1):
        if n:
            self.rows('insert into usage values(?,?,?,?) on conflict(day, team, what) do update set n=n+?', self.day(), team, what, n, n)

    def seen(self, email, app='', ends=()):
        """This account was here today, with this version of the app, and which way (ENDS): written down the first
        time and when the version is another or the way a new one, remembered after that (most requests write nothing)."""
        day = self.day()
        with self.lock:
            if self._seen[0] != day:
                self._seen = (day, {})
            had = self._seen[1].get(email)
            if not had or had[0] != app:
                self.rows('insert or ignore into active values(?,?)', day, email)
                self.rows('insert into accounts(email, first, last, app) values(?,?,?,?) on conflict(email) do update set last=excluded.last, app=excluded.app',
                          email, time.time(), time.time(), app)
            self._seen[1][email] = (app, self._ends(email, ends, had[1] if had else frozenset()))

    def saw(self, email, end):
        """This account used Co Team 3 this way today (a page in a browser, web.py), whatever app it has."""
        day = self.day()
        with self.lock:
            if self._seen[0] != day:
                self._seen = (day, {})
            had = self._seen[1].get(email)
            # not seen yet today by this run: the next request of its app writes it down (None is no version)
            self._seen[1][email] = (had[0] if had else None, self._ends(email, (end,), had[1] if had else frozenset()))

    def _ends(self, email, ends, known):
        """-> the ways known for this account today, the new ones of `ends` written down. Someone who switched off
        what is written down of how they use it is counted as before that was written: their computer was on."""
        new = set(ends) - known
        if new - {'agent'} and not self.usage_on(email):
            new &= {'agent'}
        for end in new:
            if end in ENDS:
                self.rows('insert or ignore into active_ends values(?,?,?)', self.day(), email, end)
        return known | {e for e in new if e in ENDS}

    @staticmethod
    def fits(name, props):
        """Is this an event as EVENTS describes it: its fields, all of them, each with a value it may take."""
        spec = EVENTS.get(name)
        if spec is None or not isinstance(props, dict) or not set(spec) - EVENTS_LATER.get(name, set()) <= set(props) <= set(spec):
            return False
        for k, v in props.items():
            allowed = spec[k]
            if allowed is bool:
                ok = isinstance(v, bool)
            elif allowed is int:
                ok = isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= SECONDS_MAX
            else:
                ok = isinstance(v, str) and v in allowed
            if not ok:
                return False
        return True

    def event(self, email, team, client, version, name, props, at=None):
        """Write down one thing that happened (EVENTS), as the user id: not the address. at: when it happened (a
        computer sends what it wrote down a while later), at most a week ago. -> whether it was kept."""
        now = time.time()
        at = at if isinstance(at, (int, float)) and not isinstance(at, bool) and now - 7 * 86400 <= at <= now + 60 else now
        with self.lock:
            if not (self.fits(name, props) and client in ENDS):
                self.rows("insert into meta values('events_dropped', '1') on conflict(k) do update set v=cast(v as integer)+1")
                return False
            if not self.usage_on(email):        # they switched it off: nothing of theirs is kept, and nothing is wrong
                return False
            day = self.day_of(at)
            if self._pruned != day:             # once a day: what is older than EVENT_DAYS goes
                self._pruned = day
                self.rows('delete from events where day<?', self.day(EVENT_DAYS))
            a = self.row('select id from accounts where email=?', email)
            user = (a['id'] if a else '') or ''
            self.rows('insert into events(at, day, user, team, client, version, name, props) values(?,?,?,?,?,?,?,?)', at, day,
                      user, team or '', client, str(version or '')[:20], name, json.dumps(props, sort_keys=True))
            return True

    # ---- computers that started for the first time, and what their owners send when something is wrong ----
    def hello(self, install, version, by, ip=''):
        """A computer ran Co Team 3 for the first time. Nobody is logged in yet: nothing of anyone is kept, the address
        only counts how often it may be said (never written down)."""
        if not isinstance(install, str) or not INSTALL_ID.match(install) or by not in STARTED_BY:
            raise Refuse(400, 'bad_hello')
        if ip and not self.often.allow('hello|' + ip, *HELLO_LIMIT):
            raise Refuse(429, 'too_often')
        if by == 'other':           # not the Mac app nor the small agent program: a core run by hand (a trial, a test) is not a computer
            return {'ok': True}
        with self.lock:
            self.rows('insert or ignore into installs(id, first, day, version, by) values(?,?,?,?,?)', install, time.time(), self.day(),
                      version[:20] if isinstance(version, str) and version[:1].isdigit() else '', by)
        return {'ok': True}

    def link(self, email, install):
        """A computer that started for the first time is this person's (once; not when they switched off what is written down)."""
        if install in self._linked or not INSTALL_ID.match(install or ''):
            return
        with self.lock:
            self._linked.add(install)
            if self.usage_on(email):
                self.rows("update installs set user=?, linked=? where id=? and user=''", email, time.time(), install)

    def diagnose(self, email, body, note, version):
        """What its owner chose to send when something is wrong: the app's logs, which the page showed them first."""
        if not isinstance(body, str) or not body.strip() or len(body) > DIAG_MAX or not isinstance(note or '', str):
            raise Refuse(400, 'bad_diagnostics')
        if not self.often.allow('diag|' + email, *DIAG_LIMIT):
            raise Refuse(429, 'too_often', 'Sent %d times today already.' % DIAG_LIMIT[0])
        with self.lock:
            self.rows('delete from diagnostics where at<?', time.time() - DIAG_DAYS * 86400)
            self.rows('insert into diagnostics(at, email, version, note, body) values(?,?,?,?,?)', time.time(), email,
                      str(version or '')[:20], (note or '').strip()[:DIAG_NOTE], body)
        return {'ok': True}

    def admin_diagnostics(self):
        with self.lock:
            return {'list': [dict(r) for r in self.rows('select n, at, email, version, note, length(body) size from diagnostics order by n desc limit 100')]}

    def admin_diagnostic(self, n):
        with self.lock:
            r = self.row('select n, at, email, version, note, body from diagnostics where n=?', int(n))
            if not r:
                raise Refuse(404, 'no_such')
            return dict(r)

    def _reach(self, days):
        """From a download to a team, the last `days` days: the Mac app downloaded, the command for the small agent
        program fetched, computers that started for the first time, of them those someone logged in on, and of those
        the ones whose owner is in a team now."""
        since = self.day(days - 1)
        one = lambda sql, *a: self.row(sql, *a)['n'] or 0
        return {'dl_mac': one("select sum(n) n from usage where team='' and what='dl_mac' and day>=?", since),
                'dl_agent': one("select sum(n) n from usage where team='' and what='dl_agent' and day>=?", since),
                'opened': one('select count(*) n from installs where day>=?', since),
                'by': {b: one('select count(*) n from installs where day>=? and by=?', since, b) for b in STARTED_BY},
                'logged_in': one("select count(*) n from installs where day>=? and user<>''", since),
                'in_team': one("select count(*) n from installs i where day>=? and user<>'' and exists(select 1 from members m where m.email=i.user)", since)}

    def events_in(self, team, email, events, version):
        """What a computer of this member wrote down, in one batch: [{'at', 'name', 'props'}]. -> how many were kept,
        and whether they let it be written down (so that a computer learns it was switched off elsewhere)."""
        if not isinstance(events, list) or len(events) > EVENTS_AT_ONCE:
            raise Refuse(400, 'bad_events')
        if not self.often.allow('events|' + email, *EVENTS_LIMIT):
            raise Refuse(429, 'too_often')
        with self.lock:
            self.member(team, email)
            kept = sum(1 for e in events if isinstance(e, dict) and
                       self.event(email, team, 'agent', version if isinstance(version, str) else '', e.get('name'), e.get('props'), e.get('at')))
            return {'kept': kept, 'usage': self.usage_on(email), 'lang': self.lang_of(email)}

    def events_of(self, name, since):
        """The fields of every event of this kind since that day."""
        return [json.loads(r['props']) for r in self.rows('select props from events where name=? and day>=?', name, since)]

    def stats(self, days=14):
        """How much the relay is used, from what it counted. Nothing that is kept is opened for this."""
        def one(sql, *args):
            return self.row(sql, *args)['n'] or 0
        with self.lock:
            d7, d30, today = self.day(6), self.day(29), self.day()
            plans = {p: 0 for p in self.plans}
            for t in self.rows('select plan, count(*) n from teams group by plan'):
                plans[t['plan'] if t['plan'] in plans else 'free'] += t['n']
            written = {w: {'all': one('select sum(n) n from usage where what=?', w), 'd7': one('select sum(n) n from usage where what=? and day>=?', w, d7)}
                       for w in 'qa'}
            daily = []
            for back in range(max(1, days)):
                day = self.day(back)
                daily.append({'day': day, 'active': one('select count(*) n from active where day=?', day),
                              'questions': one("select sum(n) n from usage where what='q' and day=?", day),
                              'answers': one("select sum(n) n from usage where what='a' and day=?", day)})
            return {'day': today,
                    'teams': dict(plans, all=sum(plans.values()), used_7d=one("select count(distinct team) n from usage where day>=? and what in ('q', 'a')", d7)),
                    'accounts': {'in_teams': one('select count(distinct email) n from members'),
                                 'invited': one('select count(distinct email) n from invites where email not in (select email from members)'),
                                 'no_team': one('select count(distinct email) n from sessions where email not in (select email from members)')},
                    'active': {'today': one('select count(*) n from active where day=?', today),
                               'd7': one('select count(distinct email) n from active where day>=?', d7),
                               'd30': one('select count(distinct email) n from active where day>=?', d30)},
                    'questions': written['q'], 'answers': written['a'], 'daily': daily}

    def teams(self):
        """Every team, for whoever runs the relay: which one a paying customer's is, is looked up here."""
        with self.lock:
            out = []
            for t in self.rows('select id, name, made from teams order by made'):
                plan, seats, used = self.room(t['id'])
                out.append({'id': t['id'], 'name': t['name'], 'made': self.day_of(t['made']), 'plan': plan, 'seats': seats, 'used': used,
                            'members': self.row('select count(*) n from members where team=?', t['id'])['n'],
                            'admins': self._admins(t['id'])})
            return out

    def day_of(self, at):
        return time.strftime('%Y-%m-%d', time.gmtime((at or 0) + self.tz * 3600))

    def changes(self, team, email, since=0, rev=-1, wait=0):
        """Every file this member may read that changed after `since`, oldest first. With `wait`, the answer is held
        back for up to that many seconds until there is one, or until the team's list is no longer at `rev`."""
        until = time.time() + max(0, min(float(wait or 0), WAIT_MAX))
        with self.lock:
            while True:
                m, t = self.member(team, email), self.row('select seq, rev from teams where id=?', team)
                found = [f for f in self.rows('select * from files where team=? and seq>? order by seq', team, since)
                         if self.may(m, f['path'], False)]
                left = until - time.time()
                if found or (rev >= 0 and t['rev'] != rev) or left <= 0:
                    break
                if self.waiting.get(email, 0) >= WAITERS:     # one account holding the relay's connections: not this one
                    raise Refuse(429, 'too_many_waits')
                self.waiting[email] = self.waiting.get(email, 0) + 1         # a computer that waits here is an app that is open
                try:
                    self.news.wait(left)
                finally:
                    self.waiting[email] -= 1
                    if not self.waiting[email]:
                        del self.waiting[email]
            more, found = len(found) > PAGE, found[:PAGE]
            return {'seq': found[-1]['seq'] if more else t['seq'], 'rev': t['rev'], 'more': more,
                    'files': [{'path': f['path'], 'by': f['by'], 'author': f['author'], 'seq': f['seq'], 'gone': bool(f['gone']),
                               'body': None if f['gone'] else self._opened(team, f)} for f in found]}

    def _opened(self, team, f):
        return json.loads(self.vault.open(self.team_key(team), f['body'], ('%s|%s' % (team, f['path'])).encode('utf-8')).decode('utf-8'))

    # ---- what whoever runs the relay does: by command, and from the page at /admin ----
    def did(self, by, what):
        """One line of what was done to the relay by hand, and by whom: read on the page at /admin."""
        self.rows('insert into admin_log(at, by, what) values(?,?,?)', time.time(), by, what)

    def delete_team(self, team, by='operator'):
        """A team and all it kept here, gone for good: its people, its invitations, its conversations, its key. What
        was counted of it by the day stays counted. Its members' computers find themselves outside."""
        with self.lock:
            t = self.row('select name from teams where id=?', team)
            if not t:
                raise Refuse(404, 'no_team')
            for table in ('files', 'members', 'invites', 'log'):
                self.rows('delete from %s where team=?' % table, team)
            self.rows('delete from teams where id=?', team)
            self._keys.pop(team, None)
            self.did(by, 'deleted team "%s" (%s) and all it kept' % (t['name'], team))
            self.news.notify_all()
            return {'name': t['name']}

    def block(self, email, off, by='operator'):
        """Switch an account off: it is logged out everywhere at once and cannot log in. Or on again. What it wrote
        stays where it is."""
        email = self.address(email)
        with self.lock:
            if not self.row('select 1 from accounts where email=?', email):
                raise Refuse(404, 'no_account')
            self.rows('update accounts set off=? where email=?', 1 if off else 0, email)
            if off:
                self.rows('delete from sessions where email=?', email)
                self.rows('delete from codes where email=?', email)
            self.did(by, ('switched off %s' if off else 'switched %s on again') % email)
            self.news.notify_all()
        return {}

    # invitation codes
    def new_codes(self, n, note='', by='operator', sent_to=''):
        """-> n codes nobody has yet, written down as new."""
        if not (isinstance(n, int) and 0 < n <= 500):
            raise Refuse(400, 'bad_number')
        note, out = (note or '').strip()[:80] if isinstance(note, str) else '', []
        with self.lock:
            while len(out) < n:
                code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
                if not self.row('select 1 from invite_codes where code=?', code):
                    self.rows("insert into invite_codes(code, note, made, state, sent_to, sent_at) values(?,?,?,'new',?,?)",
                              code, note, time.time(), sent_to, time.time() if sent_to else None)
                    out.append(code)
            if not sent_to:
                self.did(by, 'made %d invitation codes%s' % (n, ', note "%s"' % note if note else ''))
        return out

    def void_code(self, code, by='operator'):
        with self.lock:
            had = self.row('select state from invite_codes where code=?', self.code_of(code))
            if not had:
                raise Refuse(404, 'no_code')
            if had['state'] == 'used':
                raise Refuse(409, 'used_code', 'This code was used: the team it started is not undone by this.')
            self.rows("update invite_codes set state='void' where code=?", self.code_of(code))
            self.did(by, 'voided invitation code %s' % self.code_of(code))
        return {}

    def send_codes(self, emails, note='', by='operator'):
        """A new code for each address, mailed to it with where the app is. All of them or none when the relay may
        not send so many mails today any more. -> {'sent': [[address, code]], 'unmailed': [address]}; a code whose
        mail did not go out is voided, so that none is out there which nobody was told."""
        if not isinstance(emails, list) or not emails or len(emails) > 200:
            raise Refuse(400, 'bad_emails')
        emails = list(dict.fromkeys(self.address(e) for e in emails))
        left = self.mail_left(True)
        if left is not None and len(emails) > left:
            raise Refuse(409, 'mail_left', 'The relay may send %d more mails today, not %d.' % (left, len(emails)), left=left, asked=len(emails))
        sent, unmailed = [], []
        for e in emails:
            code = self.new_codes(1, note, by, sent_to=e)[0]
            try:
                self.send(e, *self.code_mail(code), new=True)
                sent.append([e, code])
                # who asked for one and was waiting has it now
                self.rows("update asks set state='sent', code=?, sent_at=?, how='operator' where email=? and state='waiting'", code, time.time(), e)
            except Refuse:
                self.rows("update invite_codes set state='void' where code=?", code)
                unmailed.append(e)
        if sent:
            self.did(by, 'mailed invitation codes to %d addresses%s' % (len(sent), ', note "%s"' % note if (note or '').strip() else ''))
        return {'sent': sent, 'unmailed': unmailed}

    def codes(self):
        return [dict(c) for c in self.rows('select * from invite_codes order by made desc, code')]

    def code_mail(self, code):
        """-> (subject, text) of the mail that brings somebody their invitation code. In English, as every mail is."""
        web = getattr(self.web, 'url', '') if self.web else ''
        return ('Your invite code for Co Team 3: %s' % code,
                'Your invite code is %s. It is tied to this email address.\n\n1. Download the Mac app (Apple silicon)%s\n'
                '2. Sign in with this email address. The code is filled in for you.\n3. Start your team (up to %s people).\n%s\nThe code works once.'
                % (code, ': ' + self.app_url if self.app_url else '.', self.plans['free'] or 'any number of',
                   '\nOr start on the web first: %s\n' % web if web else ''))

    def mine(self, email):
        """me(), and where codes are asked for: where this person is with a code of their own, and how many people the
        team it starts may have (None: as many as it likes)."""
        out = self.me(email)
        if self.need_code:
            out['apply'] = dict(self.applied(email), seats=self.plans['free'])
        return out

    # ---- asking for a code ----
    def apply_set(self):
        """-> (are codes given by the relay itself to who asks, how many a day). Kept in the database: changed on the page at /admin."""
        kept = {r['k']: r['v'] for r in self.rows("select k, v from meta where k in ('apply_auto', 'apply_per_day')")}
        per_day = kept.get('apply_per_day')
        return kept.get('apply_auto', '1') != '0', int(per_day) if per_day and per_day.isdigit() else APPLY_PER_DAY

    def set_apply(self, auto, per_day, by='operator'):
        if not isinstance(auto, bool) or not (isinstance(per_day, int) and not isinstance(per_day, bool) and 0 <= per_day <= 500):
            raise Refuse(400, 'bad_apply')
        with self.lock:
            self.rows("insert or replace into meta values('apply_auto', ?)", '1' if auto else '0')
            self.rows("insert or replace into meta values('apply_per_day', ?)", str(per_day))
            self.did(by, 'codes for those who ask: %s' % ('given by the relay, %d a day' % per_day if auto else 'given by hand'))
        return self.apply_view()

    def day_start(self, day=None):
        """When that day (today) began, where the relay's day begins."""
        return calendar.timegm(time.strptime(day or self.day(), '%Y-%m-%d')) - self.tz * 3600

    def given_today(self):
        """How many codes the relay gave by itself today (those whoever runs it sent are not counted)."""
        return self.row("select count(*) n from asks where how in ('auto', 'fill') and sent_at>=?", self.day_start())['n']

    def _waits_for(self, ask, auto):
        """What someone who asked is waiting for: 'full' a day that has a code left, 'approve' whoever runs the relay."""
        return 'full' if auto and ask['mac'] == 'as' else 'approve'

    def applied(self, email):
        """Where this person is with a code of their own. {'state': 'none'}: never asked. 'got': a code is theirs and
        not used yet ('code'), asked for or sent to them. 'waiting': asked, none yet ('why': 'full' or 'approve').
        'used': had one."""
        with self.lock:
            mine = self.row("select code from invite_codes where sent_to=? and state='new' order by sent_at desc", email)
            if mine:
                return {'state': 'got', 'code': mine['code']}
            ask = self.row('select * from asks where email=?', email)
            if not ask:
                return {'state': 'none'}
            return {'state': 'waiting', 'why': self._waits_for(ask, self.apply_set()[0])} if ask['state'] == 'waiting' else {'state': 'used'}

    def apply(self, email, mac, people, role='', why='', lang=''):
        """Someone who has no code asks for one. One asking for each account: asked again, it says where they are."""
        if not self.need_code:
            raise Refuse(400, 'no_codes', 'This relay asks for no invitation code.')
        if mac not in APPLY_MACS or people not in APPLY_PEOPLE:
            raise Refuse(400, 'bad_apply')
        role = role if role in APPLY_ROLES else ''
        why = why.strip()[:APPLY_TEXT] if isinstance(why, str) else ''
        with self.lock:
            had = self.applied(email)
            if had['state'] != 'none':
                return had
            now, (auto, per_day) = time.time(), self.apply_set()
            give = auto and mac == 'as' and self.given_today() < per_day
            code = self.new_codes(1, APPLY_NOTE, 'apply', sent_to=email)[0] if give else ''
            self.rows('insert into asks(email, at, mac, people, role, why, lang, state, code, sent_at, how) values(?,?,?,?,?,?,?,?,?,?,?)',
                      email, now, mac, people, role, why, lang if lang in LANGS else '', 'sent' if give else 'waiting', code,
                      now if give else None, 'auto' if give else '')
            out = self.applied(email)
        if out.get('why') == 'approve':
            self.remind()
        return out

    def apply_mail(self, email):
        """Their code, mailed to them with what to do next: asked for on a phone, to go on at a computer."""
        with self.lock:
            mine = self.row("select code from invite_codes where sent_to=? and state='new' order by sent_at desc", email)
            if not mine:
                raise Refuse(404, 'no_code')
            if not self.often.allow('codemail|' + email, 2, 86400):
                raise Refuse(429, 'too_many', 'This was mailed to you already.')
        self.send(email, *self.code_mail(mine['code']), new=True)
        return {'sent': True}

    def remind(self):
        """Someone waits for whoever runs the relay to give them a code: the admins are told by mail, once a day."""
        with self.lock:
            day = self.day()
            if not self.admins or (self.row("select v from meta where k='apply_reminded'") or {'v': ''})['v'] == day:
                return
            self.rows("insert or replace into meta values('apply_reminded', ?)", day)
            auto = self.apply_set()[0]
            n = len([a for a in self.rows("select * from asks where state='waiting'") if self._waits_for(a, auto) == 'approve'])
        page = getattr(self.web, 'api_url', '') if self.web else ''
        for admin in sorted(self.admins):
            try:
                self.send(admin, 'Co Team 3：有 %d 个人在等邀请码' % n,
                          '有 %d 个人申请了邀请码，在等你批准。\n\n到管理页的「团队和用户」里看%s' % (n, '：%s/admin' % page if page else '。'), new=True)
            except Refuse:
                pass

    def fill(self):
        """Who asked on an earlier day and found no code left gets theirs now, by mail, the earliest first, as far as
        today's codes go. Called every few minutes: what could not go out (no mail left) is tried the next time.
        -> how many got one."""
        if not self.need_code:
            return 0
        done = 0
        while True:
            with self.lock:
                auto, per_day = self.apply_set()
                left = self.mail_left(True)
                if not auto or self.given_today() >= per_day or (left is not None and left < 1):
                    return done
                ask = self.row("select a.email, a.lang from asks a left join accounts c on c.email=a.email where a.state='waiting' and a.mac='as' "
                               'and a.at<? and coalesce(c.off, 0)=0 order by a.at limit 1', self.day_start())
                if not ask:
                    return done
                code = self.new_codes(1, APPLY_NOTE, 'apply', sent_to=ask['email'])[0]
                self.rows("update asks set state='sent', code=?, sent_at=?, how='fill' where email=?", code, time.time(), ask['email'])
            try:                # the mail goes without the lock held: a mail server that is slow does not hold everybody up
                self.send(ask['email'], *self.code_mail(code), new=True)
            except Refuse:
                with self.lock:
                    self.rows("update invite_codes set state='void' where code=?", code)
                    self.rows("update asks set state='waiting', code='', sent_at=null, how='' where email=?", ask['email'])
                return done
            done += 1

    def mail_view(self):
        """For the page at /admin: the day's mails, and the share of them for people who are in no team yet."""
        return {'left': self.mail_left(), 'cap': self.limits['mail_day'][0], 'sent': self.mailed(),
                'new_left': self.mail_left(True), 'new_cap': self.limits['mail_new'][0]}

    def apply_view(self):
        """For the page at /admin: how codes are given, how many went out today, how many people wait."""
        auto, per_day = self.apply_set()
        return {'auto': auto, 'per_day': per_day, 'given': self.given_today(),
                'waiting': self.row("select count(*) n from asks where state='waiting'")['n']}

    def mail_left(self, new=False):
        """How many more mails may go out today (None: as many as there are). new: to people who are in no team yet."""
        cap, share = self.limits['mail_day'][0], self.limits['mail_new'][0]
        left = max(0, cap - self.mailed()) if cap else None
        if new and share:
            mine = max(0, share - self.mailed('mail_new'))
            left = mine if left is None else min(left, mine)
        return left

    # the page's own login: a code by mail like any other, for the addresses named as admins, and over sooner
    def admin_start(self, email, ip=''):
        """Says the same to everybody: who asks does not learn which addresses are admins."""
        email, now = self.address(email), time.time()
        if ip and not self.often.allow('ip|' + ip, *self.limits['ip_codes']) or not self.often.allow('to|admin|' + email, *self.limits['email_codes']):
            raise Refuse(429, 'too_many', 'Too many codes were asked for. Try again in an hour.')
        if email in self.admins and self.strikes('admin|' + email) < WRONG_DAY:
            code = '%06d' % secrets.randbelow(10 ** 6)
            self.rows('insert or replace into codes values(?,?,?,?,?)', 'admin|' + email, digest('admin|' + email + code), now + CODE_LIFE, 0, now)
            # mailed after the answer: an admin's address is not told apart by a slower answer, nor by a refusal
            self.mailing = threading.Thread(target=self._admin_mail, args=(email, code), daemon=True)
            self.mailing.start()
        return {'sent': True}

    def _admin_mail(self, email, code):
        try:
            self.send(email, 'Your Co Team 3 admin code: %s' % code,
                      'Enter this code on the relay\'s admin page: %s\n\nIt works for 10 minutes. If you did not ask for it, ignore this mail.' % code)
        except Refuse as e:
            print('admin code not mailed: %s' % e.code, file=sys.stderr)

    def admin_finish(self, email, code, ip=''):
        email, code, key = self.address(email), re.sub(r'\D', '', str(code or '')), 'admin|' + self.address(email)
        with self.lock:
            self._guessing(key, ip)
            had = self.row('select * from codes where email=?', key)
            if email not in self.admins or not had or had['expires'] < time.time() or had['tries'] >= CODE_TRIES:
                self.rows('delete from codes where email=?', key)
                raise Refuse(400, 'expired', 'Ask for a new code.')
            if not hmac.compare_digest(had['hash'], digest(key + code)):
                self.rows('update codes set tries=tries+1 where email=?', key)
                self._wrong(key, ip)
                raise Refuse(400, 'wrong_code')
            self.rows('delete from codes where email=?', key)
            token = secrets.token_urlsafe(32)
            self.rows('delete from admin_sessions where made<?', time.time() - ADMIN_HOURS * 3600)
            self.rows('insert into admin_sessions values(?,?,?)', digest(token), email, time.time())
            self.did(email, 'signed in to the admin page')
        return {'token': token, 'email': email, 'hours': ADMIN_HOURS}

    def admin_who(self, token):
        found = self.row('select email, made from admin_sessions where hash=?', digest(token or '')) if token else None
        if not found or time.time() - found['made'] > ADMIN_HOURS * 3600 or found['email'] not in self.admins:
            raise Refuse(401, 'login')
        return found['email']

    def admin_out(self, token):
        self.rows('delete from admin_sessions where hash=?', digest(token or ''))
        return {}

    # what the page shows. Counts, names, addresses and times: nothing that is kept is opened for any of it
    def _between(self, table, column, day):
        """How many rows of `table` have their `column` (a time) on that day."""
        start = calendar.timegm(time.strptime(day, '%Y-%m-%d')) - self.tz * 3600         # that day's midnight, where the relay's day begins
        return self.row('select count(*) n from %s where %s>=? and %s<?' % (table, column, column), start, start + 86400)['n']

    def _daily(self, day):
        one = lambda sql, *args: self.row(sql, *args)['n'] or 0
        return {'day': day, 'signups': self._between('accounts', 'first', day), 'teams': self._between('teams', 'made', day),
                'active': one('select count(*) n from active where day=?', day),
                'ends': {e: one('select count(*) n from active_ends where day=? and kind=?', day, e) for e in ENDS},
                'questions': one("select sum(n) n from usage where what='q' and day=?", day),
                'answers': one("select sum(n) n from usage where what='a' and day=?", day)}

    def _web_week(self):
        """The page in a browser, the last seven days: how often it was opened (and whether its Mac was on then), and
        how often something only the Mac does was not done (and why)."""
        since = self.day(6)
        opens, fails = self.events_of('web_open', since), self.events_of('web_mac_fail', since)
        return {'opens': len(opens), 'mac': {k: len([o for o in opens if o['mac'] == k]) for k in EVENTS['web_open']['mac']},
                'fails': len(fails), 'why': {k: len([f for f in fails if f['why'] == k]) for k in EVENTS['web_mac_fail']['why']}}

    def _work_week(self):
        """Questions, drafts and answers, the last seven days, from what computers and pages wrote down (EVENTS).
        Times: how long it took for half of them, and for three in four."""
        since = self.day(6)
        ev = {n: self.events_of(n, since) for n in ('ask', 'draft_done', 'answer_sent', 'redo', 'set_confirm', 'set_tool', 'set_read', 'notice')}

        def part(values, share):
            v = sorted(values)
            return v[min(len(v) - 1, int(len(v) * share))] if v else None

        def count(items, key, values):
            return {k: len([i for i in items if i[key] == k]) for k in values}
        asks, drafts, sent = ev['ask'], ev['draft_done'], ev['answer_sent']
        answered = [a for a in sent if a['how'] in ('as_is', 'edited', 'own', 'auto') and not a['to_self']]
        waited = [a['wait_s'] for a in answered if a['how'] in ('as_is', 'edited')]
        tools = []
        for t in TOOLS + ('none',):
            mine = [d for d in drafts if d['tool'] == t]
            if mine:
                ok = [d['seconds'] for d in mine if d['result'] == 'ok']
                tools.append({'tool': t, 'n': len(mine), 'ok': len(ok), 'half_s': part(ok, 0.5)})
        return {'asks': {'n': len(asks), 'to': count(asks, 'to', ('self', 'colleague')), 'more': len([a for a in asks if a['more']]),
                         'web': len([a for a in asks if a['via'] == 'web'])},
                'drafts': {'n': len(drafts), 'result': count(drafts, 'result', EVENTS['draft_done']['result']), 'tools': tools,
                           'again': len([d for d in drafts if d['again']]),
                           # since the cores said it: how many had something the agent was not sure of, and what became of them
                           'told': len([d for d in drafts if 'unsure' in d]), 'unsure_any': len([d for d in drafts if d.get('unsure')]),
                           'unsure_items': sum(d.get('unsure') or 0 for d in drafts),
                           'held': {k: len([d for d in drafts if d.get('held') == k]) for k in EVENTS['draft_done']['held']}},
                'notices': {'n': len(ev['notice']), 'shown': len([x for x in ev['notice'] if x['shown']]),
                            'backup': len([x for x in ev['notice'] if not x['shown'] and x['backup']])},
                'answers': {'n': len(sent), 'how': count(sent, 'how', EVENTS['answer_sent']['how']), 'to_self': len([a for a in sent if a['to_self']]),
                            'web': len([a for a in sent if a['via'] == 'web']),
                            'total_half': part([a['total_s'] for a in answered], 0.5), 'total_3q': part([a['total_s'] for a in answered], 0.75),
                            'wait_half': part(waited, 0.5), 'wait_3q': part(waited, 0.75)},
                'redo': count(ev['redo'], 'kind', ('rewrite', 'again')),
                'settings': {'confirm_off': len([x for x in ev['set_confirm'] if not x['on']]), 'confirm_on': len([x for x in ev['set_confirm'] if x['on']]),
                             'tool': len(ev['set_tool']), 'read_off': len([x for x in ev['set_read'] if not x['on']]),
                             'read_on': len([x for x in ev['set_read'] if x['on']])},
                'off': self.row('select count(*) n from accounts where usage_off=1')['n']}

    def admin_overview(self):
        with self.lock:
            return {'today': self._daily(self.day()), 'mail': self.mail_view(),
                    'notes': [r['note'] for r in self.rows("select distinct note from invite_codes where note<>'' order by note")],
                    'need_code': self.need_code, 'tz': self.tz, 'free_seats': self.plans['free'], 'version': VERSION,
                    'apply': self.apply_view()}

    def admin_people(self):
        """The teams, the accounts in them, and who is not in a team yet (and why)."""
        with self.lock:
            acct = {a['email']: dict(a) for a in self.rows('select * from accounts')}
            teams, users, inside = [], [], set()
            for t in self.rows('select * from teams order by made desc'):
                plan, seats, used = self.room(t['id'])
                people = [dict(m) for m in self.rows('select email, name, role, joined from members where team=? order by joined', t['id'])]
                asked = [i['email'] for i in self.rows('select email from invites where team=? order by at', t['id'])]
                count = lambda what: self.row('select sum(n) n from usage where team=? and what=?', t['id'], what)['n'] or 0
                teams.append({'id': t['id'], 'name': t['name'], 'made': t['made'], 'plan': plan, 'seats': seats, 'used': used, 'code': t['code'] or '',
                              'members': people, 'invited': asked, 'questions': count('q'), 'answers': count('a'), 'bytes': t['bytes'] or 0,
                              'last': max([(acct.get(m['email']) or {}).get('last') or 0 for m in people] or [0])})
                for m in people:
                    a = acct.get(m['email']) or {}
                    inside.add(m['email'])
                    users.append({'email': m['email'], 'name': m['name'], 'team': t['name'], 'team_id': t['id'], 'role': m['role'], 'first': a.get('first'),
                                  'last': a.get('last'), 'app': a.get('app') or '', 'off': bool(a.get('off'))})
            waiting = []
            asked = {}
            for i in self.rows('select i.email, t.name from invites i join teams t on t.id=i.team order by i.at'):
                asked.setdefault(i['email'], i['name'])
            sent = {c['sent_to'] for c in self.rows("select sent_to from invite_codes where state='new' and sent_to<>''")}
            asks, auto = {a['email']: a for a in self.rows('select * from asks')}, self.apply_set()[0]
            for email in sorted(set(acct) | set(asked), key=lambda e: -((acct.get(e) or {}).get('first') or 0)):
                if email in inside:
                    continue
                a, ask = acct.get(email) or {}, asks.get(email)
                # why they are in no team: invited and not come, has a code and did not use it, asked for one and waits
                # (for a day with one left, or for whoever runs the relay), or logged in and did not ask
                why = 'invited' if email in asked else 'code_sent' if email in sent else \
                    'ask_' + self._waits_for(ask, auto) if ask and ask['state'] == 'waiting' else 'no_code'
                waiting.append({'email': email, 'first': a.get('first'), 'last': a.get('last'), 'off': bool(a.get('off')), 'why': why,
                                'team': asked.get(email, ''),
                                'ask': {'at': ask['at'], 'mac': ask['mac'], 'people': ask['people'], 'role': ask['role'], 'text': ask['why']} if ask else None})
            return {'teams': teams, 'users': users, 'waiting': waiting}

    def admin_data(self, note='', days=14):
        """How far the teams got, step by step, and the last days one by one. With `note`: the teams started with
        codes that have this note. The last step counts teams that are a week old and had a question answered in
        their second week."""
        with self.lock:
            codes = [c for c in self.rows('select * from invite_codes') if not note or c['note'] == note]
            by_code = {c['team'] for c in codes if c['state'] == 'used' and c['team']}
            teams = [t for t in self.rows('select * from teams') if not note or t['id'] in by_code]
            now, week = time.time(), 7 * 86400

            def stayed(t):
                if now - t['made'] < week:
                    return False
                return bool(self.row("select 1 from usage where team=? and what='a' and day>=? and day<?", t['id'],
                                     self.day_of(t['made'] + week), self.day_of(t['made'] + 2 * week)))
            old = [t for t in teams if now - t['made'] >= week]
            # before the codes, for those that were asked for: who logged in and was in no team (so saw where one asks), who asked
            asks = {a['email'] for a in self.rows('select email from asks')}
            outside = {a['email'] for a in self.rows('select email from accounts')} - {m['email'] for m in self.rows('select email from members')} \
                - {i['email'] for i in self.rows('select email from invites')}
            first = [['opened', len(asks | outside)], ['applied', len(asks)]] if self.need_code and note in ('', APPLY_NOTE) else []
            steps = first + [['codes', len([c for c in codes if c['state'] != 'void'])], ['teams', len(teams)],
                     ['invited', len([t for t in teams if t['first_invite']])], ['joined', len([t for t in teams if t['first_join']])],
                     ['asked', len([t for t in teams if t['first_q']])], ['answered', len([t for t in teams if t['first_a']])],
                     ['stayed', len([t for t in old if stayed(t)])]]
            return {'steps': steps, 'week_old': len(old), 'daily': [self._daily(self.day(back)) for back in range(max(1, min(int(days), 90)))],
                    'web': self._web_week(), 'work': self._work_week(), 'reach': {'d7': self._reach(7), 'd30': self._reach(30)}, 'ends_since': self.row('select min(day) d from active_ends')['d'] or '',
                    'notes': [r['note'] for r in self.rows("select distinct note from invite_codes where note<>'' order by note")], 'tz': self.tz}

    def admin_status(self):
        with self.lock:
            apps = [a['app'] for a in self.rows("select app from accounts where app<>'' and last>?", time.time() - 30 * 86400)]
            newest = max(apps, key=app_order) if apps else ''
            backup = self.row("select v from meta where k='backup_at'")
            try:
                size = os.path.getsize(self.path)
            except OSError:
                size = 0
            return {'version': VERSION, 'started': self.started, 'online': len(self.waiting), 'db_bytes': size,
                    'mail': self.mail_view(),
                    'backup_at': float(backup['v']) if backup else None, 'newest_app': newest,
                    'old_apps': len([a for a in apps if app_order(a) < app_order(newest)]), 'min_app': self.min_app,
                    'aes': self.vault.aes is not None, 'events_dropped': int((self.row("select v from meta where k='events_dropped'") or {'v': 0})['v']), 'need_code': self.need_code, 'team_mb': self.team_bytes // 1048576,
                    'log': [dict(r) for r in self.rows('select at, by, what from admin_log order by n desc limit 60')]}

    def admin_seats(self, team, seats, by):
        with self.lock:
            t = self.row('select name, plan from teams where id=?', team)
            if not t:
                raise Refuse(404, 'no_team')
            used = self.room(team)[2]
            if not (isinstance(seats, int) and 0 < seats <= 1000) or seats < used:
                raise Refuse(400, 'bad_seats', 'Not fewer than the %d who are in or invited.' % used, used=used)
            self.rows('update teams set seats=? where id=?', seats, team)
            self.note(team, 'operator', 'plan', '', 'seats=%d' % seats)
            self.did(by, 'team "%s" may have %d people' % (t['name'], seats))
            self.changed(team)
        return {'seats': seats}

    def admin_role(self, team, email, by):
        with self.lock:
            t = self.row('select name from teams where id=?', team)
            if not t or not self.row('select 1 from members where team=? and email=?', team, email):
                raise Refuse(404, 'no_member')
            self.rows("update members set role='admin' where team=? and email=?", team, email)
            self.note(team, 'operator', 'made_admin', email)
            self.did(by, 'made %s an admin of team "%s"' % (email, t['name']))
            self.changed(team)
        return {}

    def admin_delete(self, team, name, by):
        """The team's name has to be typed: nothing is deleted by a slip of the hand."""
        t = self.row('select name from teams where id=?', team)
        if not t:
            raise Refuse(404, 'no_team')
        if not isinstance(name, str) or name.strip() != t['name'].strip():
            raise Refuse(400, 'bad_name', 'Type the team\'s name to delete it.')
        return self.delete_team(team, by)


def routes(r):
    """(method, path pattern) -> what is done. `e` is the logged-in address, `b` the JSON body, `q` the query."""
    T = r'/v1/teams/([0-9a-f]{12})'
    return [
        ('POST', r'/v1/teams', lambda e, b, q: r.create(e, b.get('name'), b.get('me') or '', b.get('code'))),
        ('GET', r'/v1/me', lambda e, b, q: r.mine(e)),
        ('PUT', r'/v1/me/usage', lambda e, b, q: r.set_usage(e, b.get('on'))),
        ('PUT', r'/v1/me/lang', lambda e, b, q: r.set_lang(e, b.get('lang'))),
        ('POST', r'/v1/diagnostics', lambda e, b, q: r.diagnose(e, b.get('body'), b.get('note'), b.get('version'))),
        ('POST', T + '/events', lambda e, b, q, t: r.events_in(t, e, b.get('events'), b.get('version'))),
        ('GET', T, lambda e, b, q, t: r.view(t, e)),
        ('POST', T + '/invites', lambda e, b, q, t: r.invite(t, e, b.get('emails'))),
        ('DELETE', T + '/invites/([^/]+)', lambda e, b, q, t, who: r.uninvite(t, e, who.lower())),
        ('POST', T + '/join', lambda e, b, q, t: r.join(t, e, b.get('name') or '')),
        ('PUT', T + '/members/([^/]+)', lambda e, b, q, t, who: r.set_role(t, e, r.email_of(t, who), b.get('role'))),
        ('DELETE', T + '/members/([^/]+)', lambda e, b, q, t, who: r.remove(t, e, r.email_of(t, who))),
        ('PUT', T + '/rules', lambda e, b, q, t: r.set_rules(t, e, b)),
        ('PUT', T + '/device', lambda e, b, q, t: r.set_device(t, e, b.get('device'), b.get('name'))),
        ('PUT', T + '/name', lambda e, b, q, t: r.set_name(t, e, b.get('name'))),
        ('POST', T + '/files', lambda e, b, q, t: r.write(t, e, b.get('put'), b.get('remove'))),
        ('GET', T + '/changes', lambda e, b, q, t: r.changes(t, e, int(q.get('since', 0)), int(q.get('rev', -1)), float(q.get('wait', 0)))),
        ('GET', T + '/log', lambda e, b, q, t: r.history(t, e)),
        ('GET', T + '/calls', lambda e, b, q, t: r.mac_calls(t, e, float(q.get('wait', 0)))),
        ('POST', T + '/calls/([0-9a-f]{24})', lambda e, b, q, t, cid: r.mac_reply(t, e, cid, b.get('status'), b.get('value'))),
        ('POST', r'/v1/apply', lambda e, b, q: r.apply(e, b.get('mac'), b.get('people'), b.get('role') or '', b.get('why') or '', b.get('lang') or '')),
        ('POST', r'/v1/apply/mail', lambda e, b, q: r.apply_mail(e)),
    ]


def admin_routes(r):
    """The same for the page at /admin. `e` is the admin who is logged in there."""
    T = r'/v1/admin/teams/([0-9a-f]{12})'
    return [
        ('GET', r'/v1/admin/overview', lambda e, b, q: r.admin_overview()),
        ('GET', r'/v1/admin/codes', lambda e, b, q: {'codes': r.codes()}),
        ('POST', r'/v1/admin/codes', lambda e, b, q: {'codes': r.new_codes(b.get('n'), b.get('note'), e)}),
        ('POST', r'/v1/admin/codes/void', lambda e, b, q: r.void_code(b.get('code'), e)),
        ('POST', r'/v1/admin/codes/send', lambda e, b, q: r.send_codes(b.get('emails'), b.get('note'), e)),
        ('PUT', r'/v1/admin/apply', lambda e, b, q: r.set_apply(b.get('auto'), b.get('per_day'), e)),
        ('GET', r'/v1/admin/people', lambda e, b, q: r.admin_people()),
        ('PUT', T + '/seats', lambda e, b, q, t: r.admin_seats(t, b.get('seats'), e)),
        ('PUT', T + '/admins', lambda e, b, q, t: r.admin_role(t, r.address(b.get('email')), e)),
        ('POST', T + '/delete', lambda e, b, q, t: r.admin_delete(t, b.get('name'), e)),
        ('POST', r'/v1/admin/accounts/switch', lambda e, b, q: r.block(b.get('email'), bool(b.get('off')), e)),
        ('GET', r'/v1/admin/data', lambda e, b, q: r.admin_data(q.get('note', ''), int(q.get('days', 14)))),
        ('GET', r'/v1/admin/status', lambda e, b, q: r.admin_status()),
        ('GET', r'/v1/admin/diagnostics', lambda e, b, q: r.admin_diagnostics()),
        ('GET', r'/v1/admin/diagnostics/(\d{1,9})', lambda e, b, q, n: r.admin_diagnostic(n)),
    ]


def admin_page():
    """The page itself: one file beside this one."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'admin.html'), 'rb') as f:
        return f.read()


def table_of(relay):
    """The routes an app may ask for, ready to be matched: (method, pattern, what is done, what the log calls it)."""
    name = lambda p: re.sub(r'\([^)]*\)', ':x', p)        # a pattern, never a path: a path may hold somebody's address
    return [(m, re.compile('^%s$' % p), f, name(p)) for m, p, f in routes(relay)]


def too_old(relay, app, protocol):
    """Can an app that says this version and this protocol (0: it says none) not talk to this relay."""
    if protocol:
        return protocol < relay.min_protocol
    return bool(relay.min_app) and version(app) < version(relay.min_app)


def dispatch(relay, table, method, path, query, body, token, ip, app, protocol=0, ends=(), install=''):
    """One request of an app, whoever passes it on: the HTTP handler below, or web.py from within this process for a
    browser. ends: which ways the person is using Co Team 3, as far as this request says (ENDS). -> (what the log calls
    it, what is answered). Raises Refuse."""
    if (method, path) == ('GET', '/v1/health'):
        return path, {'ok': True, 'version': VERSION, 'min_app': relay.min_app, 'need_code': relay.need_code}
    if (method, path) == ('POST', '/v1/login/start'):
        return path, relay.login_start(body.get('email'), ip)
    if (method, path) == ('POST', '/v1/login/finish'):
        return path, relay.login_finish(body.get('email'), body.get('code'), ip)
    if (method, path) == ('POST', '/v1/logout'):
        return path, relay.logout(token)
    if (method, path) == ('POST', '/v1/connect'):
        return path, relay.connect(body.get('code'), ip)
    if (method, path) == ('POST', '/v1/hello'):
        return path, relay.hello(body.get('install'), body.get('version'), body.get('by'), ip)
    for m, pattern, act, what in table:
        found = pattern.match(path)
        if found and m == method:
            who = relay.who(token)
            if too_old(relay, app, protocol):
                raise Refuse(426, 'old_app', 'This version of the app is too old for this relay. Update it.', min_app=relay.min_app, app=app,
                             download=relay.app_url)
            relay.seen(who, app, ends)
            if install:
                relay.link(who, install)
            return what, act(who, body, query, *found.groups())
    raise Refuse(404, 'no_such')


def handler(relay):
    # what a request is called in the log: its pattern, never its path (a path may hold somebody's address)
    name = lambda p: re.sub(r'\([^)]*\)', ':x', p)
    table = table_of(relay)
    admin = [(m, re.compile('^%s$' % p), f, name(p)) for m, p, f in admin_routes(relay)]
    OPEN = ('/v1/health', '/v1/login/start', '/v1/login/finish', '/v1/logout', '/v1/connect', '/v1/hello', '/v1/admin/login/start', '/v1/admin/login/finish', '/v1/admin/logout', '/admin')

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        timeout = 60            # a connection that sends nothing for a minute (between requests, or within one) is closed

        def log_message(self, *args):
            pass

        def answer(self, status, value, kind='application/json; charset=utf-8', headers=()):
            """headers: more of them, [(name, value)]: a cookie, or the page's own policy (web.py), which then stands
            instead of the admin page's."""
            data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.status = status
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            own = {k.lower() for k, _ in headers}
            if kind.startswith('text/html'):         # a page: shown in no frame, and it loads nothing from elsewhere
                self.send_header('X-Frame-Options', 'DENY')
                self.send_header('Referrer-Policy', 'no-referrer')
                if 'content-security-policy' not in own:
                    self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'")
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            if self.command != 'HEAD':           # asked what it is, not for it: the same headers, no body
                self.wfile.write(data)

        def ip(self):
            named = (self.headers.get(relay.ip_header) or '').split(',')[0].strip() if relay.ip_header else ''
            return place(named or self.client_address[0])

        def body(self):
            try:
                size = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                raise Refuse(400, 'bad_json') from None
            if size < 0:            # read(-1) would read on until the connection closes, holding all of it
                raise Refuse(400, 'bad_json')
            if size > BODY_MAX:
                raise Refuse(413, 'too_big')
            try:
                value = json.loads(self.rfile.read(size).decode('utf-8')) if size else {}
            except ValueError:
                raise Refuse(400, 'bad_json') from None
            if not isinstance(value, dict):
                raise Refuse(400, 'bad_json')
            return value

        def protocol(self):
            """The protocol the app says it understands; 0 for one that says none (from before apps said it)."""
            said = (self.headers.get('X-Coteam3-Protocol') or '').strip()
            return int(said) if said.isdigit() and len(said) < 4 else 0

        def ends(self):
            """Over HTTP it is always a computer's core that asks (the Mac app's or the small agent program's), and it
            says when its owner looked at the Mac app's window a short while ago."""
            return ('agent', 'mac') if (self.headers.get('X-Coteam3-Window') or '').strip() == 'mac' else ('agent',)

        def app(self):
            """Which version of the app asks. One that does not say is the one from before apps said."""
            said = (self.headers.get('X-Coteam3-App') or '').strip()
            return said if version(said) else '0.1.0'

        def serve(self):
            began, self.status, self.what = time.time(), 0, '(unknown)'
            try:
                self.respond()
            except Refuse as e:
                self.answer(e.status, dict(e.more, error=e.code, message=e.message))
            except (ValueError, TypeError):
                self.answer(400, {'error': 'bad_request', 'message': ''})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:           # a fault of the relay's own: said as one, and written where its operator reads
                traceback.print_exc()
                try:
                    self.answer(500, {'error': 'relay_fault', 'message': ''})
                except OSError:
                    pass
            # one line for a request, without who asked or what was said. Not for the waiting every open app does all
            # day (for what changed, and for what a browser asks its Mac, and its answers), nor for what an open page reads every few
            # seconds, nor for the health check: those would bury the rest
            quiet = self.status == 200 and (self.what.endswith(('/changes', '/calls', '/calls/:x')) or self.what == '/v1/health'
                                            or self.command == 'GET' and self.what == '/api/:x')
            if relay.access_log and not quiet:
                relay.access_log('%s %s %d %dms' % (self.command, self.what, self.status, (time.time() - began) * 1000))

        def respond(self):
            url = urlparse(self.path)
            path, query = unquote(url.path), {k: v[0] for k, v in parse_qs(url.query).items()}
            if path in OPEN:
                self.what = path
            body = self.body() if self.command in ('POST', 'PUT') else {}
            token = (self.headers.get('Authorization') or '').partition('Bearer ')[2].strip()
            if relay.web and path != '/admin' and not path.startswith('/v1/'):
                self.what = '/api/:x' if path.startswith('/api/') else '/(page)'
                # HEAD (what a download manager or a link preview asks first): as GET, without the body (answer)
                return relay.web.serve(self, 'GET' if self.command == 'HEAD' and not path.startswith('/api/') else self.command, path, query, body)
            if path == '/admin' or path.startswith('/v1/admin/'):
                if not relay.admins:            # no admins named: the relay has no such page, and says nothing of one
                    raise Refuse(404, 'no_such')
                if (self.command, path) == ('GET', '/admin'):
                    return self.answer(200, admin_page(), 'text/html; charset=utf-8')
                if (self.command, path) == ('POST', '/v1/admin/login/start'):
                    return self.answer(200, relay.admin_start(body.get('email'), self.ip()))
                if (self.command, path) == ('POST', '/v1/admin/login/finish'):
                    return self.answer(200, relay.admin_finish(body.get('email'), body.get('code'), self.ip()))
                if (self.command, path) == ('POST', '/v1/admin/logout'):
                    return self.answer(200, relay.admin_out(token))
                for method, pattern, act, what in admin:
                    found = pattern.match(path)
                    if found and method == self.command:
                        self.what = what
                        return self.answer(200, act(relay.admin_who(token), body, query, *found.groups()))
                raise Refuse(404, 'no_such')
            self.what, value = dispatch(relay, table, self.command, path, query, body, token, self.ip(), self.app(), self.protocol(), self.ends(),
                                         (self.headers.get('X-Coteam3-Install') or '').strip()[:40])
            return self.answer(200, value)

        do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = serve

    return Handler


class Server(ThreadingHTTPServer):
    # How many connections may wait to be taken. Python's own 5 is for a desk: when many apps come at one moment (a
    # relay that was started again, a team that all open their computers at nine), the ones beyond it are turned away
    request_queue_size = 256
    daemon_threads = True

    def handle_error(self, request, client_address):
        """An app that went away in the middle (its computer slept, its network changed) is not a fault to write down."""
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def serve(relay, host='127.0.0.1', port=8787):
    return Server((host, port), handler(relay))


def daily(relay, every=600):
    """What the relay does by itself as time passes, looked at every ten minutes: the codes of a new day for those who
    asked before it (Relay.fill)."""
    while True:
        try:
            relay.fill()
        except Exception:                   # a fault here is written down and tried again; it never stops the relay
            traceback.print_exc()
        time.sleep(every)


def the_key(a):
    """The relay's key: from RELAY_KEY (base64 of 32 bytes), else from the key file, which is made the first time.
    Whoever has this key and the database can read what is kept. Kept in the data folder it guards a copy of the
    database alone (a backup); to guard the whole disk, keep it elsewhere and name it with --key-file or RELAY_KEY."""
    if os.environ.get('RELAY_KEY'):
        key = base64.b64decode(os.environ['RELAY_KEY'])
    else:
        path = a.key_file or os.path.join(a.data, 'relay.key')
        if not os.path.exists(path):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as f:
                f.write(base64.b64encode(os.urandom(32)).decode() + '\n')
        with open(path) as f:
            key = base64.b64decode(f.read().strip())
    if len(key) != 32:
        sys.exit('The relay\'s key has to be 32 bytes, in base64.')
    return key


def stats_text(s):
    """What --stats prints."""
    plans = '，'.join('%s %d' % ({'free': '免费', 'paid': '付费'}.get(k, k), n) for k, n in s['teams'].items() if k not in ('all', 'used_7d'))
    lines = ['Co Team 3 中转服务 · 使用数据（%s）' % s['day'], '',
             '团队：%d 个（%s）' % (s['teams']['all'], plans),
             '  最近 7 天有人提问或回答的团队：%d 个' % s['teams']['used_7d'],
             '账号：%d 个在团队里；%d 个收到邀请还没加入；%d 个登录了但不在任何团队' % (
                 s['accounts']['in_teams'], s['accounts']['invited'], s['accounts']['no_team']),
             '开着应用并登录了的账号：今天 %d 个，最近 7 天 %d 个，最近 30 天 %d 个' % (s['active']['today'], s['active']['d7'], s['active']['d30']),
             '问题：累计 %d 个，最近 7 天 %d 个' % (s['questions']['all'], s['questions']['d7']),
             '回答：累计 %d 个，最近 7 天 %d 个' % (s['answers']['all'], s['answers']['d7']),
             '', '最近 %d 天，每天：' % len(s['daily']), '日期          开着应用的账号   问题   回答']
    lines += ['%s  %14d  %5d  %5d' % (d['day'], d['active'], d['questions'], d['answers']) for d in s['daily']]
    lines += ['', '说明：问题和回答在第一次写入时计数，之后被删除也不减。对话内容是加密存的，统计时没有打开。']
    return '\n'.join(lines)


def teams_text(teams):
    """What --teams prints."""
    lines = ['团队 ID       套餐   已占名额/上限   建于        名字  （管理员）']
    for t in teams:
        lines.append('%s  %-5s  %s/%s  %s  %s  （%s）' % (
            t['id'], {'free': '免费', 'paid': '付费'}.get(t['plan'], t['plan']), t['used'], '不限' if t['seats'] is None else t['seats'],
            t['made'], t['name'], '、'.join(t['admins'])))
    return '\n'.join(lines + ['共 %d 个团队。已占名额 = 已加入的人 + 收到邀请还没加入的人。' % len(teams)])


def operate(a):
    """What whoever runs the relay does to it from the command line, while it runs or not: these need neither the
    relay's key nor a mail server, and open nothing that is kept."""
    path = os.path.join(a.data, 'relay.db')
    if not os.path.exists(path):
        sys.exit('There is no relay database in %s (--data, or RELAY_DATA).' % a.data)
    relay = Relay(path, DevMail(quiet=True), free_seats=a.free_seats, tz_hours=a.tz_hours)
    try:
        if a.set_admin:
            team, email = a.set_admin[0], a.set_admin[1].lower()
            with relay.lock:
                if not relay.row('select 1 from members where team=? and email=?', team, email):
                    sys.exit('%s is not a member of team %s.' % (email, team))
                relay.rows("update members set role='admin' where team=? and email=?", team, email)
                relay.note(team, 'operator', 'made_admin', email)
                relay.changed(team)
            print('%s is now an admin of team %s.' % (email, team))
        elif a.set_plan:
            team, plan = a.set_plan
            try:
                now = relay.set_plan(team, plan, a.seats)
            except Refuse as e:
                sys.exit({'no_team': 'There is no team %s (see --teams).' % team, 'bad_seats': '--seats has to be 1 or more.'}.get(e.code) or e.message)
            print('团队 %s 现在是%s：%s，已占 %d 个名额。' % (team, {'free': '免费版', 'paid': '付费版'}.get(now['plan'], now['plan']),
                                                  '人数不限' if now['seats'] is None else '最多 %d 人' % now['seats'], now['used']))
        elif a.teams:
            print(json.dumps(relay.teams(), ensure_ascii=False, indent=1) if a.json else teams_text(relay.teams()))
        elif a.stats:
            found = relay.stats(a.days)
            print(json.dumps(found, ensure_ascii=False, indent=1) if a.json else stats_text(found))
        elif a.new_codes:
            made = relay.new_codes(a.new_codes, a.note)
            print(json.dumps(made) if a.json else '\n'.join(made + ['%d 个邀请码，每个能建一个团队，用一次就作废。' % len(made)]))
        elif a.codes:
            found = relay.codes()
            if a.json:
                print(json.dumps(found, ensure_ascii=False, indent=1))
            else:
                state = {'new': '没用过', 'used': '已用', 'void': '已作废'}
                print('\n'.join(['邀请码  状态    备注  （发给了谁 / 谁用的 / 建的团队）'] + [
                    '%s  %s  %s  （%s / %s / %s）' % (c['code'], state.get(c['state'], c['state']), c['note'] or '-', c['sent_to'] or '-',
                                                   c['used_by'] or '-', c['team_name'] or '-') for c in found] + ['共 %d 个。' % len(found)]))
        elif a.delete_team:
            t = relay.row('select name from teams where id=?', a.delete_team)
            if not t:
                sys.exit('There is no team %s (see --teams).' % a.delete_team)
            if (a.confirm or '').strip() != t['name'].strip():
                sys.exit('Team %s is "%s". To delete it and all it keeps, for good, add: --confirm "%s"' % (a.delete_team, t['name'], t['name']))
            relay.delete_team(a.delete_team)
            print('团队「%s」（%s）和它保存的全部内容已删除，不能恢复。' % (t['name'], a.delete_team))
    finally:
        relay.db.close()


def main(argv=None):
    p = argparse.ArgumentParser(description='The relay of Co Team 3.')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=8787)
    p.add_argument('--data', default=os.environ.get('RELAY_DATA') or os.path.expanduser('~/.coteam3-relay'),
                   help='folder for the database and its key (outside any repository: the key must not be copied with the code)')
    p.add_argument('--dev', action='store_true', help='to try it on one computer: login codes are printed here, not mailed')
    p.add_argument('--key-file', default='', help='where the relay\'s key is (default: relay.key in the data folder; or RELAY_KEY, base64)')
    p.add_argument('--allow-domains', default=os.environ.get('RELAY_ALLOW_DOMAINS', ''),
                   help='only these mail domains may log in, separated by commas (default: any)')
    p.add_argument('--client-ip-header', default=os.environ.get('RELAY_CLIENT_IP_HEADER', ''),
                   help='behind a proxy: the header it puts the real client address in (on Fly.io: Fly-Client-IP)')
    p.add_argument('--mail-per-day', type=int, default=int(os.environ.get('RELAY_MAIL_PER_DAY') or 0),
                   help='the most mails to send in a day (default: no limit)')
    p.add_argument('--mail-per-day-new', type=int, default=int(os.environ.get('RELAY_MAIL_PER_DAY_NEW') or 0),
                   help='of --mail-per-day, the most that go to people who are in no team yet (default: no share of their own)')
    p.add_argument('--free-seats', type=int, default=int(os.environ.get('RELAY_FREE_SEATS') or PLANS['free']),
                   help='how many people a team on the free plan may have, those invited counted (default: %d; 0: no limit)' % PLANS['free'])
    p.add_argument('--invite-codes', action='store_true', default=os.environ.get('RELAY_INVITE_CODES', '') not in ('', '0'),
                   help='a team is started with an invitation code only (see --new-codes, and the page at /admin)')
    p.add_argument('--signup-url', default=os.environ.get('RELAY_SIGNUP_URL', ''),
                   help='with --invite-codes: where someone without a code asks for one, shown in the app (default: nowhere)')
    p.add_argument('--admins', default=os.environ.get('RELAY_ADMINS', ''),
                   help='the mail addresses that may use the page at /admin, separated by commas (default: nobody, and no such page)')
    p.add_argument('--team-mb', type=int, default=int(os.environ.get('RELAY_TEAM_MB') or TEAM_MB),
                   help='how much one team may keep here in all, in MB (default: %d; 0: no limit)' % TEAM_MB)
    p.add_argument('--session-days', type=int, default=int(os.environ.get('RELAY_SESSION_DAYS') or SESSION_DAYS),
                   help='a login nobody used for so many days is over (default: %d; 0: never)' % SESSION_DAYS)
    p.add_argument('--min-app', default=os.environ.get('RELAY_MIN_APP', ''), help='apps from before they said a protocol, older than this version, are told to update (default: none)')
    p.add_argument('--min-protocol', type=int, default=int(os.environ.get('RELAY_MIN_PROTOCOL') or PROTOCOL),
                   help='apps that say an older protocol than this are told to update (default: %d)' % PROTOCOL)
    p.add_argument('--tz-hours', type=float, default=float(os.environ.get('RELAY_TZ_HOURS') or 0),
                   help='where a day begins for what is counted by the day, in hours east of UTC (default: 0; Beijing: 8)')
    p.add_argument('--web', action='store_true', default=os.environ.get('RELAY_WEB', '') not in ('', '0'),
                   help='also serve the page for a browser (web.py): at the address of this relay, anything but /v1/ and /admin')
    p.add_argument('--web-url', default=os.environ.get('RELAY_WEB_URL', ''),
                   help='with --web: the address people open it at, written into invitation mails (the official one: https://app.coteam3.com)')
    p.add_argument('--web-api-url', default=os.environ.get('RELAY_WEB_API_URL', ''),
                   help='with --web: the address the small agent program talks to, when not the page\'s (the official one: https://relay.coteam3.com)')
    p.add_argument('--web-dist', default=os.environ.get('RELAY_WEB_DIST', ''),
                   help='with --web: the folder the agent\'s bundle is in (default: dist beside the database)')
    p.add_argument('--web-dir', default=os.environ.get('RELAY_WEB_DIR', ''),
                   help='with --web: where what a browser\'s person has open is kept while they use it (default: a folder in the temporary one)')
    p.add_argument('--new-codes', type=int, metavar='N', help='make N invitation codes and print them, then exit')
    p.add_argument('--note', default='', help='with --new-codes: what these codes are for')
    p.add_argument('--codes', action='store_true', help='list the invitation codes, then exit')
    p.add_argument('--delete-team', metavar='TEAM', help='delete a team and all it keeps, for good, then exit (asks for --confirm)')
    p.add_argument('--confirm', metavar='NAME', help="with --delete-team: the team's name, to say it is meant")
    p.add_argument('--set-admin', nargs=2, metavar=('TEAM', 'EMAIL'), help='make a member of a team its admin, then exit')
    p.add_argument('--set-plan', nargs=2, metavar=('TEAM', 'PLAN'), help='put a team on a plan (%s), then exit' % ', '.join(PLANS))
    p.add_argument('--seats', type=int, help='with --set-plan: how many people this one team may have (default: what its plan gives)')
    p.add_argument('--teams', action='store_true', help='list the teams (id, plan, seats, admins), then exit')
    p.add_argument('--stats', action='store_true', help='say how much the relay is used, then exit')
    p.add_argument('--days', type=int, default=14, help='with --stats: how many days are listed one by one (default: 14)')
    p.add_argument('--json', action='store_true', help='with --stats or --teams: as JSON')
    p.add_argument('--backup', metavar='FILE', help='write a copy of the database to FILE, safe to take while the relay runs, then exit')
    a = p.parse_args(argv)
    if a.set_admin or a.set_plan or a.teams or a.stats or a.new_codes or a.codes or a.delete_team:
        return operate(a)
    os.makedirs(a.data, exist_ok=True)
    if a.backup:        # a copy as one file, whole even while the relay writes. It holds no key: what it says stays locked
        if os.path.exists(a.backup):
            os.remove(a.backup)
        src, dst = sqlite3.connect(os.path.join(a.data, 'relay.db')), sqlite3.connect(a.backup)
        src.execute('create table if not exists meta(k text primary key, v text)')
        src.execute("insert or replace into meta values('backup_at', ?)", (str(time.time()),))      # read on the page at /admin
        src.commit()
        src.backup(dst)
        dst.close()
        src.close()
        print('Copied the database to %s (%d bytes).' % (a.backup, os.path.getsize(a.backup)))
        return
    if a.dev:
        mail = DevMail()
    elif os.environ.get('RELAY_SMTP_HOST'):
        mail = SmtpMail(os.environ)
    else:
        sys.exit('No mail server: set RELAY_SMTP_HOST (and _PORT, _USER, _PASS, _FROM), or try it out with --dev.')
    relay = Relay(os.path.join(a.data, 'relay.db'), mail, os.environ.get('RELAY_APP_URL', ''), allow_domains=a.allow_domains.split(','),
                  key=the_key(a), limits={'mail_day': (a.mail_per_day, 86400), 'mail_new': (a.mail_per_day_new, 86400)}, ip_header=a.client_ip_header, free_seats=a.free_seats,
                  need_code=a.invite_codes, admins=a.admins.split(','), team_mb=a.team_mb, session_days=a.session_days, min_app=a.min_app,
                  tz_hours=a.tz_hours, signup_url=a.signup_url)
    relay.min_protocol = max(a.min_protocol, PROTOCOL)
    # one line for a request: what was asked for and how it ended. Nobody's address, and nothing that was said
    relay.access_log = lambda line: print(time.strftime('%Y-%m-%dT%H:%M:%SZ ', time.gmtime()) + line, flush=True)
    if relay.vault.aes is None and not a.dev:
        sys.exit('The `cryptography` package is needed to keep what is stored encrypted: python3 -m pip install cryptography\n'
                 '(To try the relay on one computer without it: --dev.)')
    if a.web:
        import web                  # beside this file; it needs the app's own code (coteam3/) beside or above it
        relay.web = web.Web(relay, sys.modules[__name__], a.web_dir or None)
        relay.web.url = a.web_url.rstrip('/')
        relay.web.api_url = a.web_api_url.rstrip('/')
        relay.web.dist = a.web_dist or relay.web.dist
    threading.Thread(target=daily, args=(relay,), daemon=True).start()
    server = serve(relay, a.host, a.port)
    print('Relay listening on http://%s:%d%s' % (a.host, server.server_address[1], ' (with the page for a browser)' if relay.web else ''), flush=True)
    print('Invitation codes: %s. Admin page: %s.' % ('asked for' if relay.need_code else 'not asked for',
          '/admin, for %d address(es)' % len(relay.admins) if relay.admins else 'none (no --admins)'), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
