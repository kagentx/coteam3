"""The shared place, kept by a relay: the small JSON files a team's members hand each other.

A copy of the files this person may read is kept in a folder here, and everything else reads that copy: reading never
waits for the network. What is written here goes into the copy at once and into a list of what is still to be sent;
`sync` sends that list and then takes in what changed at the relay since the last time. A computer that is offline
keeps writing, and what it wrote goes out with the next sync that gets through.

Which relay is a matter of one address. Without one, it is the service the author of Co Team 3 runs (OFFICIAL);
a company that runs the relay itself gives its own address once, when logging in. The two are the same program.

The relay keeps what it is given encrypted where it is kept, and gives a conversation's files to its two people
only. It is reached over HTTPS. Because the conversations are kept there and not only here, a person who logs in on
another computer finds them all again."""
import glob
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import PROTOCOL, __version__

OFFICIAL = 'https://relay.coteam3.com'      # the relay the author of Co Team 3 runs: where the app logs in when it is told no other


class BoxError(RuntimeError):
    pass


class Refused(BoxError):
    """The relay answered, and the answer is no. `code` is its word for why ('login', 'not_member', 'wrong_code', ...);
    `more` is all it answered (for 'seats': how many the team may have, how many it has, how many are left)."""

    def __init__(self, status, code, message='', more=None):
        super().__init__(message or code)
        self.status, self.code, self.more = status, code, more if isinstance(more, dict) else {}


def address(url=None):
    """The relay this computer talks to: the one given, else the one in COTEAM3_RELAY, else the author's."""
    url = (url or os.environ.get('COTEAM3_RELAY') or OFFICIAL).strip().rstrip('/')
    if not url:
        raise BoxError('no relay address: give one, or set COTEAM3_RELAY')
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    return url


class Client:
    """One relay, asked as one person (or as nobody yet: logging in needs no token)."""

    def __init__(self, url=None, token='', window=None, install=None):
        self.url, self.token = address(url), token
        self.window = window            # -> 'mac' while its owner uses the Mac app's window: said to the relay with each request
        self.install = install          # -> this computer's random number (App.install_id), '' when its owner switched it off

    def call(self, method, path, body=None, timeout=20):
        data = json.dumps(body).encode('utf-8') if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        if data is not None:
            req.add_header('Content-Type', 'application/json')
        if self.token:
            req.add_header('Authorization', 'Bearer ' + self.token)
        req.add_header('X-Coteam3-App', __version__)         # a relay may ask for a newer app than this one ('old_app')
        req.add_header('X-Coteam3-Protocol', str(PROTOCOL))     # what it understands: what the relay goes by, where it can
        if self.window and self.window():
            req.add_header('X-Coteam3-Window', self.window())   # only which window, never anything that was said or done
        if self.token and self.install and self.install():
            req.add_header('X-Coteam3-Install', self.install())     # logged in: the relay notes whose computer this is, once
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            with e:
                try:
                    said = json.loads(e.read().decode('utf-8'))
                except ValueError:
                    said = {}
            raise Refused(e.code, said.get('error') or 'http_%d' % e.code, said.get('message') or '', said) from None
        except (OSError, ValueError) as e:              # not reached, timed out, or not a relay at that address
            raise BoxError(str(e)[:300]) from None

    # ---- who I am ----
    def start(self, email):
        return self.call('POST', '/v1/login/start', {'email': email})

    def finish(self, email, code):
        out = self.call('POST', '/v1/login/finish', {'email': email, 'code': code})
        self.token = out['token']
        return out

    def me(self):
        return self.call('GET', '/v1/me')

    # ---- a team ----
    def create(self, name, me='', code=''):
        """code: an invitation code, where the relay starts teams with one only (me()['need_code'])."""
        return self.call('POST', '/v1/teams', {'name': name, 'me': me, 'code': code})

    def team(self, team):
        return self.call('GET', '/v1/teams/' + team)

    def apply(self, mac, people, role='', why='', lang=''):
        """Ask for an invitation code, saying which Mac one has and how many will use it. -> where one is with it."""
        return self.call('POST', '/v1/apply', {'mac': mac, 'people': people, 'role': role, 'why': why, 'lang': lang})

    def apply_mail(self):
        """Have one's code mailed to oneself, with what to do next."""
        return self.call('POST', '/v1/apply/mail', {})

    def join(self, team, name=''):
        return self.call('POST', '/v1/teams/%s/join' % team, {'name': name})

    def invite(self, team, emails):
        return self.call('POST', '/v1/teams/%s/invites' % team, {'emails': list(emails)})

    def set_role(self, team, email, role):
        return self.call('PUT', '/v1/teams/%s/members/%s' % (team, urllib.parse.quote(email)), {'role': role})

    def remove(self, team, email):
        return self.call('DELETE', '/v1/teams/%s/members/%s' % (team, urllib.parse.quote(email)))

    def set_rules(self, team, rules):
        return self.call('PUT', '/v1/teams/%s/rules' % team, rules)

    def set_device(self, team, device, name=None):
        return self.call('PUT', '/v1/teams/%s/device' % team, {'device': device, 'name': name})

    def history(self, team):
        return self.call('GET', '/v1/teams/%s/log' % team)['log']


class RelayBox:
    """What the rest of the program knows as "the box": save, read, find, sync, presence. `path` is the folder the
    copy is kept in, `client` a logged-in Client, `team` the team's id, `slug` this person's name in file paths."""
    STATE = '.relay.json'

    def __init__(self, path, client, team, slug):
        self.path, self.client, self.team, self.slug = path, client, team, slug
        self.lock = threading.RLock()
        self.net = threading.Lock()          # one sync at a time; taken before `lock`, never while holding it
        self.synced, self.error = 0, ''
        self.refused = ''                    # the relay's word for why the last sync was refused ('old_app': this app is too old for it)
        self.refused_more = {}               # all it answered with it ('old_app': 'download', where a newer app is, if it says)
        self.rev = 0                         # goes up whenever the copy here holds something else than before
        self.list_rev = -1                   # the team's list as the relay last numbered it (see `changed`)
        self.after = None                    # called after every sync that worked
        self.dropped = []                    # what the relay would not take: [{'paths', 'code'}], newest last
        os.makedirs(self.path, exist_ok=True)
        self._state = self._load()

    # ---- what is remembered between runs ----
    def _load(self):
        try:
            with open(os.path.join(self.path, self.STATE), encoding='utf-8') as f:
                s = json.load(f)
        except (OSError, ValueError):
            s = {}
        if s.get('team') != self.team or s.get('url') != self.client.url:
            if s:       # another team or another relay: its copy is put aside, not mixed into this one
                os.rename(self.path, '%s.was-%s' % (self.path, time.strftime('%Y%m%d-%H%M%S')))
                os.makedirs(self.path)
            s = {'team': self.team, 'url': self.client.url, 'seq': 0, 'out': []}
        s.setdefault('seq', 0)
        s.setdefault('out', [])
        return s

    def _keep(self):
        path = os.path.join(self.path, self.STATE)
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(self._state, f, ensure_ascii=False)
        os.replace(path + '.tmp', path)

    @property
    def unsent(self):
        return bool(self._state['out'])

    def ensure(self):
        os.makedirs(self.path, exist_ok=True)

    def begin(self):
        pass                                 # a relay has nothing to prepare before the first write

    # ---- the copy here ----
    def _put(self, rel, value):
        path = os.path.join(self.path, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write('\n')
        os.replace(path + '.tmp', path)

    def _drop(self, rel):
        try:
            os.remove(os.path.join(self.path, rel))
        except OSError:
            pass

    def read(self, rel):
        try:
            with open(os.path.join(self.path, rel), encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def find(self, pattern):
        with self.lock:
            return sorted(os.path.relpath(p, self.path) for p in glob.glob(os.path.join(self.path, pattern)))

    def save(self, files, message='', remove=(), send=True):
        """Write {relative path: JSON-able value} and take away the files in `remove`, here and (as soon as it can be
        reached) at the relay. Returns False when sending failed: what was written stays here and goes out with the
        next sync. send=False: only written here, which takes no network (-> None). `message` is kept for callers that
        still say what a change is; a relay has no use for it."""
        with self.lock:
            for rel in remove:
                self._drop(rel)
            for rel, value in files.items():
                self._put(rel, value)
            if files or remove:
                self._state['out'].append({'put': dict(files), 'remove': list(remove)})
                self._keep()
                self.rev += 1
        if not send:
            return None
        try:
            self.sync()
            return True
        except BoxError:
            return False

    # ---- with the relay ----
    def sync(self, wait=0):
        """Send what is waiting, then take in what changed at the relay. With `wait`, the relay holds its answer back
        for up to that many seconds until something changes (so a question arrives when it is asked, not at the next
        look). Raises BoxError when the relay cannot be reached or says no. -> did anything come in."""
        with self.net:
            try:
                came = self._sync(wait)
            except BoxError as e:
                self.error, self.refused, self.refused_more = str(e), getattr(e, 'code', ''), getattr(e, 'more', None) or {}
                raise
            self.synced, self.error, self.refused, self.refused_more = time.time(), '', '', {}
            if self.after:
                self.after()
            return came

    def _sync(self, wait):
        base = '/v1/teams/%s' % self.team
        while True:
            with self.lock:
                batch = self._state['out'][0] if self._state['out'] else None
            if batch is None:
                break
            try:
                self.client.call('POST', base + '/files', batch)
            except Refused as e:
                if e.status in (401, 429) or e.status >= 500 or e.code == 'not_member':
                    raise                    # not this batch's fault: it waits
                self.dropped = (self.dropped + [{'paths': sorted(batch['put']) + list(batch['remove']), 'code': e.code}])[-20:]
            with self.lock:                  # sent, or never to be taken: either way it is no longer waiting
                self._state['out'].pop(0)
                self._keep()
        came = False
        while True:
            out = self.client.call('GET', '%s/changes?since=%d&rev=%d&wait=%s' % (base, self._state['seq'], self.list_rev, wait),
                                   timeout=20 + wait)
            with self.lock:
                for f in out['files']:
                    if f['gone']:
                        self._drop(f['path'])
                    elif self.read(f['path']) != f['body']:
                        self._put(f['path'], f['body'])
                    else:
                        continue             # what this computer wrote itself, coming back: nothing new
                    came = True
                if came:
                    self.rev += 1
                self._state['seq'], self.list_rev = out['seq'], out['rev']
                self._keep()
            if not out.get('more'):
                return came
            wait = 0

    def wait(self, seconds):
        """Wait at the relay until something changed there or `seconds` passed, without taking anything in and
        without keeping anyone else from syncing meanwhile. -> is there something to sync for (also: something here
        still waits to be sent)."""
        if self.unsent:
            return True
        out = self.client.call('GET', '/v1/teams/%s/changes?since=%d&rev=%d&wait=%s' % (self.team, self._state['seq'], self.list_rev, seconds),
                               timeout=20 + seconds)
        return bool(out['files']) or out['rev'] != self.list_rev

    # ---- who is here ----
    def put_presence(self, slug, card):
        """This person's card, overwritten each time. Not through the list of what waits: an old card is worth nothing."""
        self.client.call('POST', '/v1/teams/%s/files' % self.team, {'put': {'presence/%s.json' % slug: card}})
        with self.lock:
            self._put('presence/%s.json' % slug, card)

    def presence(self):
        """Every card as the last sync brought it."""
        return [c for c in (self.read(rel) for rel in self.find('presence/*.json')) if isinstance(c, dict)]

    def roster(self):
        """The team as the relay has it now: its members with their keys, who its admins are, its rules."""
        return self.client.team(self.team)
