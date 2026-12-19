#!/usr/bin/env python3
"""Start Co Team 3 on this computer: the agent that looks for teammates' questions, and its page.

    python3 run.py                      the page opens in the browser
    python3 run.py --relay http://127.0.0.1:8787          with another relay than the official one (a trial on this computer)
    python3 run.py --data ~/somewhere --port 8766 --no-open

Needs Python 3.9 or later and nothing else."""
import argparse
import fcntl
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import threading
import time
import webbrowser

TRIES = 3              # starts of a new agent that never served for GOOD seconds, after which the one before is put back
GOOD = 60


def trial(core=None, tries=TRIES):
    """The small agent program, just put in place of the one before it (update_agent), is on trial: each start is
    counted (agent/trial.json), and once it served as the core for GOOD seconds it is kept (kept_well). A new one that
    was started TRIES times without that, ending each time (launchd starts it again), is taken out, the one before
    (agent.prev) put back, and its build noted so it is not taken again (agent.skip). This runs before anything of the
    core is imported: a core that cannot even be imported is put back too. -> 'put back', 'on trial' or ''"""
    core = core or os.path.dirname(os.path.abspath(__file__))
    agent = os.path.dirname(core)
    marker = os.path.join(agent, 'trial.json')
    if os.path.basename(core) != 'core' or not os.path.exists(marker):
        return ''
    try:
        with open(marker, encoding='utf-8') as f:
            t = json.load(f)
    except (OSError, ValueError):
        t = {}
    t['starts'] = int(t.get('starts') or 0) + 1
    prev = agent + '.prev'
    if t['starts'] > tries and os.path.isdir(prev):
        bad = agent + '.bad'
        shutil.rmtree(bad, ignore_errors=True)
        os.rename(agent, bad)
        os.rename(prev, agent)
        with open(agent + '.skip', 'w', encoding='utf-8') as f:
            json.dump({'build': t.get('build'), 'at': int(time.time())}, f)
        print('agent: build %s did not start; the one before is back' % t.get('build'), flush=True)
        return 'put back'
    with open(marker, 'w', encoding='utf-8') as f:
        json.dump(t, f)
    return 'on trial'


def kept_well(core=None):
    """It served as the core for GOOD seconds: no longer on trial."""
    core = core or os.path.dirname(os.path.abspath(__file__))
    try:
        os.remove(os.path.join(os.path.dirname(core), 'trial.json'))
    except OSError:
        pass


if __name__ == '__main__' and trial() == 'put back':
    sys.exit(1)             # launchd starts the agent again: the one put back

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coteam3 import __build__, __version__, keychain, models, notify, relaybox, server  # noqa: E402
from coteam3.app import App  # noqa: E402


def data_folder():
    """Everything this computer keeps, in one folder of its own in the home folder (~/.coteam3)."""
    return os.path.expanduser('~/.coteam3')


def old_folder():
    """Where it was kept before 0.2."""
    if sys.platform == 'darwin':
        return os.path.expanduser('~/Library/Application Support/Co Team 3')
    return os.path.join(os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share'), 'coteam3')


def move_old(folder):
    """The first start after the folder moved: what was kept in the old one is moved over, once. Nothing is moved
    into a folder that is already there, and nothing for a folder somebody named."""
    old = old_folder()
    if os.path.realpath(folder) != os.path.realpath(data_folder()) or os.path.exists(folder) or not os.path.isdir(old):
        return False
    try:
        os.rename(old, folder)
    except OSError:
        shutil.move(old, folder)
    return True


def vault(folder):
    """Where the login is kept: in the macOS keychain for the data folder everybody has. A folder somebody named for a
    trial keeps it in its own file, so that trials leave nothing in the keychain (COTEAM3_KEYCHAIN=1: there too; =0: never)."""
    want = os.environ.get('COTEAM3_KEYCHAIN', '')
    if want == '0' or not keychain.Vault.usable() or (want != '1' and os.path.realpath(folder) != os.path.realpath(data_folder())):
        return None
    usual = os.path.realpath(folder) == os.path.realpath(data_folder())
    return keychain.Vault('Co Team 3' if usual else 'Co Team 3 (%s)' % folder)


HERE = os.path.dirname(os.path.abspath(__file__))
LABEL = 'com.coteam3.agent'          # the small agent program's login item (launchd)


def fingerprint(core):
    """What the core's code is: a digest of run.py and every file of coteam3/ (not what Python compiled of them)."""
    h = hashlib.sha256()
    paths = [os.path.join(core, 'run.py')]
    for root, dirs, files in os.walk(os.path.join(core, 'coteam3')):
        dirs[:] = sorted(d for d in dirs if d != '__pycache__')
        paths += [os.path.join(root, f) for f in sorted(files) if not f.endswith('.pyc')]
    for p in paths:
        h.update(os.path.relpath(p, core).encode('utf-8') + b'\0')
        with open(p, 'rb') as f:
            h.update(f.read())
    return h.hexdigest()[:16]


def keep_agent(home=None, python=None, core=None, force=False, run=subprocess.run):
    """The small agent program on this Mac, at this program's own code: installed when it is not there, replaced when
    it is older (a lower __build__) or the same build with other code (a computer that is worked on), never replaced
    by an older one. It is a login item: it runs from when its owner logs in, and is started again if it ends. So one
    computer keeps one copy of the core, which the Mac app and the page in a browser both show (one_core).
    home: whose; python: the Python to copy (this one's: sys.prefix); core: where run.py and coteam3/ are.
    -> 'installed', 'same', 'newer there', or why it was not done"""
    if sys.platform != 'darwin' and run is subprocess.run:
        return 'not a Mac'
    home, python, core = home or os.path.expanduser('~'), python or sys.prefix, core or HERE
    agent = os.path.join(home, '.coteam3', 'agent')
    plist = os.path.join(home, 'Library', 'LaunchAgents', LABEL + '.plist')
    mine = {'build': __build__, 'code': fingerprint(core), 'version': __version__}
    try:
        with open(os.path.join(agent, 'stamp.json'), encoding='utf-8') as f:
            theirs = json.load(f)
    except (OSError, ValueError):
        theirs = {}
    if not force and os.path.exists(plist) and os.path.exists(os.path.join(agent, 'python', 'bin', 'python3')):
        if int(theirs.get('build') or 0) > mine['build']:
            return 'newer there'
        if theirs.get('build') == mine['build'] and theirs.get('code') == mine['code']:
            return 'same'
    if not os.path.exists(os.path.join(python, 'bin', 'python3')):
        return 'no Python to copy in %s' % python
    domain = 'gui/%d' % os.getuid()
    run(['launchctl', 'bootout', '%s/%s' % (domain, LABEL)], capture_output=True)
    new = agent + '.new'
    shutil.rmtree(new, ignore_errors=True)
    skip = shutil.ignore_patterns('__pycache__', '*.pyc', '.made')
    shutil.copytree(python, os.path.join(new, 'python'), symlinks=True, ignore=skip)
    os.makedirs(os.path.join(new, 'core'))
    shutil.copy2(os.path.join(core, 'run.py'), os.path.join(new, 'core', 'run.py'))
    shutil.copytree(os.path.join(core, 'coteam3'), os.path.join(new, 'core', 'coteam3'), ignore=skip)
    with open(os.path.join(new, 'stamp.json'), 'w', encoding='utf-8') as f:
        json.dump(mine, f)
    shutil.rmtree(agent, ignore_errors=True)
    os.rename(new, agent)
    env = {'PYTHONDONTWRITEBYTECODE': '1'}
    if os.environ.get('COTEAM3_RELAY'):
        env['COTEAM3_RELAY'] = os.environ['COTEAM3_RELAY']
    log = os.path.join(home, '.coteam3', 'agent.log')
    os.makedirs(os.path.dirname(plist), exist_ok=True)
    with open(plist, 'wb') as f:
        plistlib.dump({'Label': LABEL, 'RunAtLoad': True, 'KeepAlive': True, 'EnvironmentVariables': env,
                       'ProgramArguments': [os.path.join(agent, 'python', 'bin', 'python3'), '-I', '-B',
                                            os.path.join(agent, 'core', 'run.py'), '--no-open', '--port', '0', '--notify', '--update'],
                       'StandardOutPath': log, 'StandardErrorPath': log}, f)
    run(['launchctl', 'bootstrap', domain, plist], capture_output=True)
    return 'installed'


FOLLOWED = []        # the address this program said of another one's core, when it waited for it (one_core)


def known_port(folder):
    """The port the last core of this folder served on (core.json): what windows that are open still ask."""
    try:
        with open(os.path.join(folder, 'core.json'), encoding='utf-8') as f:
            return int(json.load(f).get('port') or 0)
    except (OSError, ValueError, AttributeError, TypeError):
        return 0


UPDATE_EVERY, UPDATE_FIRST = 6 * 3600, 120        # seconds between two looks for a newer agent; the first, after a start


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={'X-Coteam3-App': __version__})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def update_agent(relay, home=None, get=fetch):
    """The small agent program looks whether the relay has a newer one of itself (relay/agent.sh, /agent/latest.json)
    and, when it has, puts it in place of itself: downloaded, checked against the size and digest the relay said,
    unpacked beside, and the two folders swapped (the one before is kept as agent.prev). The program then ends, and
    launchd starts the new one: the core is away a few seconds, and comes back where it was (one_core).
    -> 'updated', 'current', or why not (what is there stays as it was)"""
    home = home or os.path.expanduser('~')
    try:
        said = json.loads(get(relay.rstrip('/') + '/agent/latest.json', 20).decode('utf-8')).get('agent') or {}
    except (OSError, ValueError, AttributeError) as e:
        return 'not asked: %s' % e
    if not isinstance(said.get('build'), int) or said['build'] <= __build__:
        return 'current'
    try:
        with open(os.path.join(home, '.coteam3', 'agent.skip'), encoding='utf-8') as f:
            skipped = json.load(f).get('build')
    except (OSError, ValueError, AttributeError):
        skipped = None
    if said['build'] == skipped:
        return 'that build did not start here before: waiting for a newer one'
    name = str(said.get('file') or '')
    if not name or '/' in name or not isinstance(said.get('sha256'), str):
        return 'not told what to download'
    try:
        data = get(relay.rstrip('/') + '/agent/' + name, 600)
    except OSError as e:
        return 'not downloaded: %s' % e
    if len(data) != said.get('size') or hashlib.sha256(data).hexdigest() != said['sha256']:
        return 'not what the relay said it is: nothing changed'
    agent = os.path.join(home, '.coteam3', 'agent')
    new, prev = agent + '.next', agent + '.prev'
    shutil.rmtree(new, ignore_errors=True)
    os.makedirs(new)
    archive = os.path.join(new, 'bundle.tgz')
    with open(archive, 'wb') as f:
        f.write(data)
    with tarfile.open(archive) as t:
        root = os.path.realpath(new)
        for m in t.getmembers():            # nothing of it may land outside the folder it is unpacked in
            if not os.path.realpath(os.path.join(new, m.name)).startswith(root + os.sep) or m.isdev():
                shutil.rmtree(new, ignore_errors=True)
                return 'a bundle that reaches outside its folder: nothing changed'
        if hasattr(tarfile, 'data_filter'):
            t.extractall(new, filter='data')
        else:
            t.extractall(new)
    os.remove(archive)
    if not os.path.exists(os.path.join(new, 'python', 'bin', 'python3')) or not os.path.exists(os.path.join(new, 'core', 'run.py')):
        shutil.rmtree(new, ignore_errors=True)
        return 'a bundle without the program in it: nothing changed'
    with open(os.path.join(new, 'stamp.json'), 'w', encoding='utf-8') as f:
        json.dump({'build': said['build'], 'code': fingerprint(os.path.join(new, 'core')), 'version': said.get('version', '')}, f)
    with open(os.path.join(new, 'trial.json'), 'w', encoding='utf-8') as f:      # on trial until it served well (trial)
        json.dump({'build': said['build'], 'starts': 0}, f)
    shutil.rmtree(prev, ignore_errors=True)
    if os.path.exists(agent):
        os.rename(agent, prev)
    os.rename(new, agent)
    return 'updated'


def keep_updated(app, relay=None, every=UPDATE_EVERY, first=UPDATE_FIRST):
    """The small agent program (--update): a look for a newer one of itself a while after it started, and every few
    hours after. What the relay says of the newest Mac app is kept for the page (it says when the app is older)."""
    time.sleep(first)
    while True:
        url = relaybox.address(relay or app.cfg.get('relay') or None)
        try:
            said = json.loads(fetch(url + '/agent/latest.json', 20).decode('utf-8'))
            app.latest = {'app': said.get('app'), 'url': url}
        except (OSError, ValueError, AttributeError):
            pass
        if update_agent(url) == 'updated':
            print('agent: updated; started again by launchd', flush=True)
            app.stop()
            os._exit(0)
        time.sleep(every)


def one_core(folder, port, with_parent=False, wait=0, patient=0):
    """wait: seconds to leave the core to another program that is starting (the small agent program, when the Mac app
    just made sure of it), before this one is it. patient: once the core it waited for ended, seconds to let another
    one take over first (the small agent program, started again by launchd after it updated itself) before this one
    does. A core that starts anew serves where the last one did, so that windows open on it go on.
    One core for a folder, however many are started: the Mac app's, and the small agent program that runs in the
    background. Whoever holds the folder's lock is the core; one started while another holds it says that one's
    address (so a window opened by it shows that core) and waits. When the core it waited for ends, it takes over,
    on the same port: a window that was open goes on without noticing.
    -> (the lock, held for as long as this runs; the port to serve on)"""
    lock = open(os.path.join(folder, 'core.lock'), 'a+')
    deadline = time.time() + (wait or 0)
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            break                   # another one is the core
        if time.time() >= deadline:
            return lock, known_port(folder) or port
        fcntl.flock(lock, fcntl.LOCK_UN)      # the small agent program is starting: it is to be the core, not this one
        time.sleep(0.5)
    other = known_port(folder)
    FOLLOWED.append(other)              # its address is said: a window opened by whoever started this one shows it
    print('Co Team 3 is running: http://127.0.0.1:%d/ (by another program on this computer; this one takes over if it ends)' % other, flush=True)
    parent, free_since = os.getppid(), None
    while True:
        if with_parent and os.getppid() != parent:
            os._exit(0)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            free_since = None
            time.sleep(1)
            continue
        if patient and (free_since is None or time.time() - free_since < patient):
            free_since = free_since or time.time()
            fcntl.flock(lock, fcntl.LOCK_UN)
            time.sleep(0.5)
            continue
        return lock, other or port


def serve_on(app, port, fallback=0):
    """The page on `port`, which a core that just ended may still hold for a moment. Still taken after that (by
    something else since): on `fallback`."""
    for _ in range(20):
        try:
            return server.serve(app, port)
        except OSError:
            time.sleep(0.5)
    return server.serve(app, fallback if fallback != port else 0)


def tell_owner(app):
    """The small agent program (--notify): its owner is told with the system's notifications of what the Mac app
    would tell them, while no window of the app is looking (it asks for the badge every few seconds)."""
    after = app.badge()['last']
    while True:
        time.sleep(3)
        try:
            b = app.badge(after)
        except Exception:
            continue
        after = b['last']
        if time.time() - app.watched < 20:
            continue                # a window of the Mac app tells them itself
        for e in b['events']:
            said = notify.words(e)
            if said:
                notify.post(*said)


def connect(folder, code):
    """Log this computer in with the code the page gave (relay/web.py), as the small agent program is installed. Not
    while a core of this folder runs (the Mac app): it is logged in already, and what it keeps would be written by two.
    -> the exit status"""
    lock = open(os.path.join(folder, 'core.lock'), 'a+')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print('这台电脑上的 Co Team 3 已经在运行，不用再连接。', flush=True)
        return 0
    app = App(folder, vault=vault(folder))
    status, out = app.connect(relaybox.address(None), code)
    if status != 200:
        print('没能连上：%s' % out.get('error', ''), flush=True)
        return 1
    print('已连上 %s。' % app.cfg.get('email', '') + (' %s' % out['error'] if out.get('error') else ''), flush=True)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description='Co Team 3 %s' % __version__)
    p.add_argument('--data', default=os.environ.get('COTEAM3_DATA') or data_folder(), help='where this computer keeps its keys, drafts and settings')
    p.add_argument('--port', type=int, default=8765, help='0: any port that is free (the address is printed)')
    p.add_argument('--relay', default='', help='the address of the relay to log in at (also: COTEAM3_RELAY)')
    p.add_argument('--no-open', action='store_true', help='do not open the page in the browser')
    p.add_argument('--with-parent', action='store_true', help='end when the program that started this one is gone (the Mac app)')
    p.add_argument('--keep-agent', action='store_true',
                   help='(the Mac app) keep the small agent program on this Mac at this code, and let it be the core when it is there')
    p.add_argument('--install-agent', action='store_true', help='install the small agent program from this code, whatever is there, then end')
    p.add_argument('--connect', metavar='CODE', help='log in with a one-time code the page in a browser gave (the small agent program is being installed), then end')
    p.add_argument('--update', action='store_true', help='look for a newer one of this program every few hours, and put it in place (the small agent program)')
    p.add_argument('--notify', action='store_true', help='tell its owner with system notifications while no window of the Mac app does (the small agent program)')
    a = p.parse_args(argv)
    if a.relay:
        os.environ['COTEAM3_RELAY'] = a.relay
    models.fix_env()            # started from the Finder, the tools would not be found, or would not work, otherwise
    folder = os.path.expanduser(a.data)
    if move_old(folder):
        print('moved what was kept in %s to %s' % (old_folder(), folder), flush=True)
    os.makedirs(folder, exist_ok=True)
    if a.connect:
        return connect(folder, a.connect)
    if a.install_agent:
        said = keep_agent(force=True)
        print('已装好后台 Agent。' if said == 'installed' else '后台 Agent 没装成：%s' % said, flush=True)
        return 0 if said == 'installed' else 1
    wait = 0
    if a.keep_agent and os.environ.get('COTEAM3_AGENT') == '0':
        print('agent: not kept: COTEAM3_AGENT=0', file=sys.stderr, flush=True)     # tests: the Mac's own agent is left as it is
    elif a.keep_agent:
        try:
            said = keep_agent()
        except Exception as e:          # the app runs without it, as before
            said = 'not kept: %s' % e
        print('agent: %s' % said, file=sys.stderr, flush=True)
        wait = 10 if said in ('installed', 'same', 'newer there') else 0
    lock, port = one_core(folder, a.port, a.with_parent, wait, patient=20 if wait else 0)
    app = App(folder, vault=vault(folder))
    # the first time Co Team 3 runs on this computer, its relay is told which program started it (App.hello)
    threading.Thread(target=app.hello, args=('agent' if a.update else 'app' if a.with_parent else 'other',), daemon=True).start()
    httpd = serve_on(app, port, a.port)
    app.start()
    url = 'http://127.0.0.1:%d/' % httpd.server_address[1]
    with open(os.path.join(folder, 'core.json'), 'w', encoding='utf-8') as f:     # where it is, for one started after it
        json.dump({'port': httpd.server_address[1], 'pid': os.getpid(), 'at': int(time.time()), 'build': __build__}, f)
    if not FOLLOWED or FOLLOWED[0] != httpd.server_address[1]:
        print('Co Team 3 is running: %s' % url, flush=True)
    if a.notify:
        threading.Thread(target=tell_owner, args=(app,), daemon=True).start()
    if a.update:
        threading.Thread(target=keep_updated, args=(app,), daemon=True).start()
        threading.Timer(GOOD, kept_well).start()        # it is the core, and still here: a new one is kept
    if a.with_parent:
        parent = os.getppid()

        def watch():
            while os.getppid() == parent:
                time.sleep(2)
            app.stop()
            os._exit(0)
        threading.Thread(target=watch, daemon=True).start()
    if not a.no_open:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()


if __name__ == '__main__':
    sys.exit(main())
