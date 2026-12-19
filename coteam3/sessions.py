"""What this computer keeps about each colleague who asks its agent, in its own folder (~/.coteam3):

    sessions/<colleague>/record.json    the assistant session that answers this colleague: which assistant, its id,
                                         which questions the assistant was already told the fate of
    sessions/<colleague>/turns.jsonl    each question that went to the assistant, with the draft it wrote
    sessions/<colleague>/workspace/     the folder the assistant runs in (the reader leaves the sessions run here out
                                         of what it searches: readers.ours)
    people/<colleague>/profile.json     what its owner wrote about this colleague, for the agent; on this computer only

One colleague, one session, kept as long as it can be: their every question goes on in it, so the agent knows what it
looked up and why. A new one is started only when it cannot go on (another assistant was chosen, the session cannot
be resumed, another computer); it then gets the last rounds of the conversation and the colleague's description."""
import json
import os
import re
import shutil
import time

from . import talk

ABOUT = 2000                    # the longest description of a colleague


def _safe(peer):
    return talk.slug(peer)


def _read(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


class Kept:
    def __init__(self, folder):
        self.folder = folder
        self.root = os.path.join(folder, 'sessions')

    # ---- the session ----
    def place(self, peer):
        return os.path.join(self.root, _safe(peer))

    def workspace(self, peer):
        w = os.path.join(self.place(peer), 'workspace')
        os.makedirs(w, exist_ok=True)
        return w

    def record(self, peer):
        """{'tool', 'id', 'at', 'told': [question ids whose fate the assistant was told]} or {}."""
        return _read(os.path.join(self.place(peer), 'record.json'), {})

    def save(self, peer, record):
        _write(os.path.join(self.place(peer), 'record.json'), record)

    def resumable(self, peer, tool):
        """The id of the session to go on in, or '' when a new one is to be started."""
        r = self.record(peer)
        return r.get('id', '') if r.get('tool') == tool and r.get('id') else ''

    def started(self, peer, tool, sid):
        """A new session answers this colleague from now on."""
        self.save(peer, {'tool': tool, 'id': sid, 'at': time.time(), 'told': []})

    def turn(self, peer, turn):
        os.makedirs(self.place(peer), exist_ok=True)
        with open(os.path.join(self.place(peer), 'turns.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps(dict(turn, at=time.time()), ensure_ascii=False) + '\n')

    def turns(self, peer):
        out = []
        try:
            with open(os.path.join(self.place(peer), 'turns.jsonl'), encoding='utf-8') as f:
                for line in f:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(d, dict):
                        out.append(d)
        except OSError:
            pass
        return out

    def told(self, peer, qids):
        r = self.record(peer)
        if r:
            r['told'] = sorted(set(r.get('told', [])) | set(qids))[-500:]
            self.save(peer, r)

    def renamed(self, old, new, home):
        """A colleague who was named one way is named another (their address, now their user id): what was kept for
        them moves along. Their assistant session cannot: it is tied to the folder it ran in, so it is taken away with
        what the assistants kept of it, and the next question starts a new one with the last rounds."""
        if old == new:
            return
        was = self.place(old)
        if os.path.isdir(was):
            drop_records(home, os.path.join(was, 'workspace'))
            if not os.path.exists(self.place(new)):
                os.rename(was, self.place(new))
                r = self.record(new)
                if r.get('id'):
                    self.save(new, dict(r, id='', told=[]))
        a, b = (os.path.join(self.folder, 'people', _safe(x)) for x in (old, new))
        if os.path.isdir(a) and not os.path.exists(b):
            os.rename(a, b)

    def forget(self, peer):
        """The colleague left the team: what was kept for them goes."""
        shutil.rmtree(self.place(peer), ignore_errors=True)

    # ---- what its owner wrote about a colleague ----
    def about(self, peer):
        return str(_read(os.path.join(self.folder, 'people', _safe(peer), 'profile.json'), {}).get('about', ''))

    def set_about(self, peer, text):
        text = (text or '').strip()[:ABOUT]
        path = os.path.join(self.folder, 'people', _safe(peer), 'profile.json')
        if text:
            _write(path, {'about': text, 'at': time.time()})
        else:
            try:
                os.remove(path)
            except OSError:
                pass
        return text


def drop_records(home, folder):
    """Take away what the assistants kept of the sessions the agent ran in `folder` (or below it): Claude Code's and
    Cursor's folders named after it, and Codex's logs that say they ran there. Only the agent's own; nothing of what
    its owner did with their assistants. -> how many were taken away."""
    import glob
    import json as _json
    marks = {flat(folder), flat(os.path.realpath(folder))}
    mine = lambda name: any(flat(name) == m or flat(name).startswith(m + '-') for m in marks)
    gone = 0
    for d in glob.glob(os.path.join(home, '.claude', 'projects', '*')) + glob.glob(os.path.join(home, '.cursor', 'projects', '*')):
        if os.path.isdir(d) and mine(os.path.basename(d)):
            shutil.rmtree(d, ignore_errors=True)
            gone += 1
    for f in glob.glob(os.path.join(home, '.codex', 'sessions', '**', '*.jsonl'), recursive=True):
        try:
            with open(f, encoding='utf-8', errors='replace') as fh:
                cwd = ((_json.loads(fh.readline() or '{}').get('payload') or {}).get('cwd') or '')
        except (OSError, ValueError, AttributeError):
            continue
        if cwd and mine(cwd):
            os.remove(f)
            gone += 1
    return gone


def flat(path):
    """A path as the assistants name the folder they keep its sessions in: Claude Code turns /Users/a.b/.x into
    -Users-a-b--x, Cursor into Users-a-b-x. Compared after this, both are the same."""
    return re.sub(r'[^a-z0-9]+', '-', (path or '').lower()).strip('-')
