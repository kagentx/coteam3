"""One core for a computer's folder, however many are started (run.py): the Mac app's and the small agent program
both show the same one, and one takes over, on the same port, when the other ends."""
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, ROOT)
from coteam3 import __build__, notify  # noqa: E402
import plistlib  # noqa: E402
import shutil  # noqa: E402
import run as run_py  # noqa: E402


def start(folder, port=0):
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(ROOT, 'run.py'), '--data', folder, '--port', str(port), '--no-open'],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=dict(os.environ, COTEAM3_KEYCHAIN='0'))
    line = p.stdout.readline()
    found = re.search(r'http://127\.0\.0\.1:(\d+)/', line)
    return p, int(found.group(1)) if found else None, line


def stage(port):
    c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        c.request('GET', '/api/state', headers={'Host': '127.0.0.1:%d' % port})
        return json.loads(c.getresponse().read()).get('stage')
    except OSError:
        return None
    finally:
        c.close()


class OneCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = os.path.join(self.tmp.name, 'data')
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            p.kill()
            p.wait()
            p.stdout.close()

    def run_one(self):
        p, port, line = start(self.folder)
        self.procs.append(p)
        return p, port, line

    def test_a_second_one_shows_the_first_and_takes_over_when_it_ends(self):
        first, port, _ = self.run_one()
        self.assertTrue(port)
        self.assertEqual(stage(port), 'login')
        second, same, line = self.run_one()
        self.assertEqual(same, port)                    # a window opened by the second shows the first
        self.assertIn('another program', line)
        with open(os.path.join(self.folder, 'core.json')) as f:
            self.assertEqual(json.load(f)['pid'], first.pid)
        first.kill()
        first.wait()
        deadline = time.time() + 60                     # a slow computer (GitHub's) takes longer than 15 seconds
        while time.time() < deadline and stage(port) != 'login':
            time.sleep(0.3)
        self.assertEqual(stage(port), 'login')          # the same address, served by the second now
        with open(os.path.join(self.folder, 'core.json')) as f:
            self.assertEqual(json.load(f)['pid'], second.pid)

    def test_folders_of_their_own_have_cores_of_their_own(self):
        _, a, _ = self.run_one()
        p, b, _ = start(os.path.join(self.tmp.name, 'other'))
        self.procs.append(p)
        self.assertNotEqual(a, b)


class KeepAgent(unittest.TestCase):
    """The Mac app keeps the small agent program at its own code (run.py keep_agent): one copy of the core a computer."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, 'home')
        self.python = os.path.join(self.tmp.name, 'python')             # a Python to copy: only its shape matters here
        os.makedirs(os.path.join(self.python, 'bin'))
        with open(os.path.join(self.python, 'bin', 'python3'), 'w') as f:
            f.write('#!/bin/sh\n')
        self.core = os.path.join(self.tmp.name, 'core')                  # the code, as the app carries it
        os.makedirs(self.core)
        shutil.copy2(os.path.join(ROOT, 'run.py'), self.core)
        shutil.copytree(os.path.join(ROOT, 'coteam3'), os.path.join(self.core, 'coteam3'), ignore=shutil.ignore_patterns('__pycache__'))
        self.calls = []

    def keep(self, **kw):
        return run_py.keep_agent(self.home, self.python, self.core, run=lambda argv, **k: self.calls.append(argv[:2]), **kw)

    def agent(self, *parts):
        return os.path.join(self.home, '.coteam3', 'agent', *parts)

    def test_it_is_installed_as_a_login_item_that_runs_the_copy(self):
        self.assertEqual(self.keep(), 'installed')
        self.assertTrue(os.path.exists(self.agent('core', 'coteam3', 'app.py')))
        self.assertTrue(os.path.exists(self.agent('python', 'bin', 'python3')))
        with open(os.path.join(self.home, 'Library', 'LaunchAgents', 'com.coteam3.agent.plist'), 'rb') as f:
            item = plistlib.load(f)
        self.assertEqual(item['ProgramArguments'][:4], [self.agent('python', 'bin', 'python3'), '-I', '-B', self.agent('core', 'run.py')])
        self.assertIn('--notify', item['ProgramArguments'])
        self.assertTrue(item['KeepAlive'] and item['RunAtLoad'])
        self.assertEqual(self.calls, [['launchctl', 'bootout'], ['launchctl', 'bootstrap']])

    def test_the_same_code_is_left_as_it_is_other_code_replaces_it(self):
        self.keep()
        self.calls.clear()
        self.assertEqual(self.keep(), 'same')
        self.assertEqual(self.calls, [])                  # nothing stopped or started again
        with open(os.path.join(self.core, 'coteam3', 'talk.py'), 'a') as f:
            f.write('\n# changed\n')                     # a computer that is worked on: the same build, other code
        self.assertEqual(self.keep(), 'installed')
        with open(self.agent('core', 'coteam3', 'talk.py')) as f:
            self.assertIn('# changed', f.read())

    def test_a_newer_one_there_is_never_replaced_by_an_older_one(self):
        self.keep()
        with open(self.agent('stamp.json'), 'w') as f:
            json.dump({'build': __build__ + 1, 'code': 'x'}, f)
        self.assertEqual(self.keep(), 'newer there')
        self.assertEqual(self.keep(force=True), 'installed')     # the command from the page installs what it brought


class Yield(unittest.TestCase):
    def test_the_apps_core_leaves_it_to_the_agent_starting_meanwhile(self):
        import threading
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        # the app's core, which has just made sure of the agent: it waits for it a moment (and then, as it is not the
        # core, waits for ever to take over: in a thread of its own here)
        threading.Thread(target=run_py.one_core, args=(folder, 0), kwargs={'wait': 6}, daemon=True).start()
        time.sleep(1)
        agent, port, line = start(folder)                 # launchd starts the agent a moment later
        self.addCleanup(lambda: (agent.kill(), agent.wait(), agent.stdout.close()))
        self.assertNotIn('another program', line)        # the agent is the core, not the app's
        with open(os.path.join(folder, 'core.json')) as f:
            self.assertEqual(json.load(f)['pid'], agent.pid)


class Update(unittest.TestCase):
    """The small agent program puts a newer one of itself in its place (run.py update_agent)."""

    def setUp(self):
        import hashlib
        import io
        import tarfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, 'home')
        os.makedirs(os.path.join(self.home, '.coteam3', 'agent', 'core'))
        with open(os.path.join(self.home, '.coteam3', 'agent', 'core', 'run.py'), 'w') as f:
            f.write('# the one before\n')

        def bundle(files):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode='w:gz') as t:
                for name, body in files.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(body)
                    t.addfile(info, io.BytesIO(body))
            return buf.getvalue()
        self.bundle = bundle
        self.good = bundle({'python/bin/python3': b'#!/bin/sh\n', 'core/run.py': b'# the new one\n', 'core/coteam3/__init__.py': b''})
        self.digest = lambda data: hashlib.sha256(data).hexdigest()
        self.served = {}

    def get(self, url, timeout):
        return self.served[url.rsplit('/', 1)[1]]

    def offer(self, data, build=None, sha=None):
        self.served = {'latest.json': json.dumps({'agent': {'build': build or __build__ + 1, 'version': '0.0.2', 'file': 'a.tgz',
                                                            'size': len(data), 'sha256': sha or self.digest(data)}}).encode(),
                       'a.tgz': data}
        return run_py.update_agent('https://relay.example', self.home, get=self.get)

    def run_py_text(self):
        with open(os.path.join(self.home, '.coteam3', 'agent', 'core', 'run.py')) as f:
            return f.read()

    def test_a_newer_one_takes_its_place_and_the_one_before_is_kept(self):
        self.assertEqual(self.offer(self.good), 'updated')
        self.assertEqual(self.run_py_text(), '# the new one\n')
        with open(os.path.join(self.home, '.coteam3', 'agent', 'stamp.json')) as f:
            self.assertEqual(json.load(f)['build'], __build__ + 1)
        self.assertTrue(os.path.exists(os.path.join(self.home, '.coteam3', 'agent.prev', 'core', 'run.py')))

    def test_one_not_newer_or_not_what_was_said_changes_nothing(self):
        self.assertEqual(self.offer(self.good, build=__build__), 'current')
        self.assertIn('nothing changed', self.offer(self.good, sha='0' * 64))
        self.assertIn('nothing changed', self.offer(self.bundle({'../../evil': b'x', 'python/bin/python3': b'', 'core/run.py': b''})))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, 'evil')))
        self.assertIn('nothing changed', self.offer(self.bundle({'core/run.py': b''})))          # no Python in it
        self.assertEqual(self.run_py_text(), '# the one before\n')

    def test_a_new_one_that_never_starts_well_is_taken_out_and_the_one_before_put_back(self):
        self.assertEqual(self.offer(self.good), 'updated')
        core = os.path.join(self.home, '.coteam3', 'agent', 'core')
        for _ in range(run_py.TRIES):                      # it ends each time before it served well; launchd starts it again
            self.assertEqual(run_py.trial(core), 'on trial')
        self.assertEqual(run_py.trial(core), 'put back')
        self.assertEqual(self.run_py_text(), '# the one before\n')
        self.assertTrue(os.path.exists(os.path.join(self.home, '.coteam3', 'agent.bad', 'core', 'run.py')))
        self.assertIn('did not start here before', self.offer(self.good))          # that build is not taken again
        self.assertEqual(self.run_py_text(), '# the one before\n')
        self.assertEqual(self.offer(self.good, build=__build__ + 2), 'updated')    # a newer one is

    def test_a_new_one_that_served_well_is_kept(self):
        self.offer(self.good)
        core = os.path.join(self.home, '.coteam3', 'agent', 'core')
        self.assertEqual(run_py.trial(core), 'on trial')
        run_py.kept_well(core)
        for _ in range(run_py.TRIES + 2):                  # started again later, as often as it likes
            self.assertEqual(run_py.trial(core), '')
        self.assertEqual(self.run_py_text(), '# the new one\n')

    def test_a_new_one_whose_code_cannot_even_be_imported_is_put_back(self):
        agent = os.path.join(self.home, '.coteam3', 'agent')
        shutil.rmtree(agent)
        os.makedirs(os.path.join(agent, 'core', 'coteam3'))
        shutil.copy2(os.path.join(ROOT, 'run.py'), os.path.join(agent, 'core', 'run.py'))
        with open(os.path.join(agent, 'core', 'coteam3', '__init__.py'), 'w') as f:
            f.write('raise SystemExit("broken")\n')                   # a new one that ends as soon as it starts
        with open(os.path.join(agent, 'trial.json'), 'w') as f:
            json.dump({'build': __build__ + 1, 'starts': 0}, f)
        os.makedirs(os.path.join(self.home, '.coteam3', 'agent.prev', 'core'))
        with open(os.path.join(self.home, '.coteam3', 'agent.prev', 'core', 'run.py'), 'w') as f:
            f.write('# the one before\n')
        said = []
        for _ in range(run_py.TRIES + 1):                  # what launchd does: start it again each time it ends
            p = subprocess.run([sys.executable, '-I', '-B', os.path.join(agent, 'core', 'run.py'), '--no-open'],
                               capture_output=True, text=True, timeout=60)
            said.append(p.stdout + p.stderr)
        self.assertIn('the one before is back', said[-1])
        self.assertEqual(self.run_py_text(), '# the one before\n')
        with open(os.path.join(self.home, '.coteam3', 'agent.skip')) as f:
            self.assertEqual(json.load(f)['build'], __build__ + 1)

    def test_a_program_that_is_not_the_agent_is_never_on_trial(self):
        self.assertEqual(run_py.trial(ROOT), '')           # the Mac app's own core, or one run from the repository

    def test_a_relay_that_cannot_be_asked_changes_nothing(self):
        def down(url, timeout):
            raise OSError('no network')
        self.assertIn('not asked', run_py.update_agent('https://relay.example', self.home, get=down))
        self.assertEqual(self.run_py_text(), '# the one before\n')


class ComesBack(unittest.TestCase):
    def test_a_core_started_anew_serves_where_the_last_one_did(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        first, port, _ = start(folder)
        first.kill()
        first.wait()
        first.stdout.close()
        again, same, line = start(folder)                  # launchd starts the agent again, with --port 0
        self.addCleanup(lambda: (again.kill(), again.wait(), again.stdout.close()))
        self.assertEqual(same, port)                       # a window open on the last one goes on
        self.assertNotIn('another program', line)

    def test_the_apps_core_lets_the_agent_come_back_first(self):
        import threading
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        agent, port, _ = start(folder)
        took = []
        threading.Thread(target=lambda: took.append(run_py.one_core(folder, 0, patient=8)), daemon=True).start()
        time.sleep(1)
        agent.kill()                                       # the agent updated itself and ended
        agent.wait()
        agent.stdout.close()
        time.sleep(2)
        back, same, line = start(folder)                   # and launchd started it again
        self.addCleanup(lambda: (back.kill(), back.wait(), back.stdout.close()))
        self.assertEqual((same, took), (port, []))         # the agent is the core again, not the app's
        self.assertNotIn('another program', line)


class Notify(unittest.TestCase):
    def test_the_words_are_the_mac_apps_and_say_where_to_look(self):
        self.assertEqual(notify.words({'kind': 'draft', 'who': 'Mia', 'unsure': 2}),
                         ('Mia 问了你一个问题', '草稿已写好，有 2 处拿不准，等你确认' + notify.WHERE))
        self.assertEqual(notify.words({'kind': 'answer', 'who': 'Mia', 'answer': 'talk'}), ('Mia 想和你当面聊', '你问的问题改成当面聊'))
        self.assertIsNone(notify.words({'kind': 'nothing'}))

    def test_a_name_never_becomes_a_command(self):
        ran = []
        notify.post('a" & do shell script "x', 'b', run=lambda argv, **kw: ran.append(argv))
        if sys.platform == 'darwin':
            self.assertEqual(ran[0][-2:], ['a" & do shell script "x', 'b'])         # an argument, not in the script's text
            self.assertNotIn('do shell script', ' '.join(ran[0][:-2]))


if __name__ == '__main__':
    unittest.main()
