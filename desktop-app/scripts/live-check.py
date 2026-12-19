#!/usr/bin/env python3
"""Try the finished Mac app end to end, with the real Claude Code of this computer. Not part of `npm test`: it opens
the app's window for a minute and has the assistant write two drafts.

    python3 scripts/live-check.py                               the app in out.noindex/
    python3 scripts/live-check.py "/Applications/Co Team 3.app"   another copy of it
    python3 scripts/live-check.py --source                      no app: the program behind it, run from this folder
    python3 scripts/live-check.py --model haiku

What it does: starts a relay for the trial and a colleague's core from source (Alex), then the app itself (Mia), each
with a folder of its own in a temporary place. Nothing of the person's own login, data or keychain is touched.
The relay asks for an invitation code, as the official one does, when the app is new enough to know of codes (0.1.1).
  A. Alex starts the team (with a code) and asks; the app's agent drafts from two sample notes; Mia confirms; Alex has the answer.
  B. Mia switches the confirming off; Alex asks again; the agent sends the answer itself.
Ends with exit code 0 when both happened, and leaves nothing running."""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
p = argparse.ArgumentParser()
p.add_argument('app', nargs='?', default=os.path.join(REPO, 'desktop-app', 'out.noindex', 'Co Team 3-darwin-arm64', 'Co Team 3.app'))
p.add_argument('--source', action='store_true', help='not the app: its core, run from this folder')
p.add_argument('--model', default='sonnet')
p.add_argument('--relay-port', type=int, default=8797)
p.add_argument('--alex-port', type=int, default=8798)
a = p.parse_args()
APP, RELAY, ALEX = os.path.abspath(a.app), a.relay_port, a.alex_port
L = tempfile.mkdtemp(prefix='coteam3-live-')
procs, ok = [], {'A': False, 'B': False}

# The sample notes carry dates near today: with fixed dates the notes grow old, and an assistant that is careful with
# old plans, as it should be, then keeps answers for its owner that this check expects it to send.
def _day(shift, form='%Y-%m-%d'):
    return time.strftime(form, time.localtime(time.time() + shift * 86400))


_LAUNCH = '%s（周%s）' % (_day(2), '一二三四五六日'[time.localtime(time.time() + 2 * 86400).tm_wday])
NOTES = {
    'release.md': '# 2.4 版本发布计划\n\n最后更新：%s，负责人：林夏\n\n'
                  '- 上线时间：%s上午 10:00。%s 周会已确认，不延期。\n'
                  '- 支付回调压测：%s 已做完，结果达标。详细数字见 loadtest.md。\n'
                  '- 发布负责人：林夏。回滚负责人：陈一帆。\n- 上线前剩下的事：无。检查清单 %s 已全部打勾。\n'
                  % (_day(-1), _LAUNCH, _day(-1, '%m-%d'), _day(-4), _day(-1, '%m-%d')),
    'loadtest.md': '# 支付回调压测报告\n\n- 压测日期：%s\n- 结论：达标\n- P99 延迟：180 毫秒（目标：300 毫秒以内）\n'
                   '- 错误率：0.02%%（目标：0.1%% 以内）\n- 压测人：陈一帆\n' % _day(-4),
}


def call(port, path, body=None):
    req = urllib.request.Request('http://127.0.0.1:%d/api/%s' % (port, path),
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Content-Type': 'application/json', 'Origin': 'http://127.0.0.1:%d' % port} if body is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        return {'http': e.code, 'said': e.read().decode()[:300]}


def code(email):
    for _ in range(40):
        got = re.findall(r'\[mail to %s\] Your Co Team 3 code: (\d+)' % re.escape(email), open(L + '/relay.log').read())
        if got:
            return got[-1]
        time.sleep(0.25)


def start(args, log, env=None):
    proc = subprocess.Popen(args, stdout=open(log, 'w'), stderr=subprocess.STDOUT, env=env, cwd=REPO, start_new_session=True)
    procs.append(proc)
    return proc


def running(pattern):
    out = subprocess.run(['ps', '-axo', 'pid=,command='], capture_output=True, text=True).stdout
    return [line.strip()[:120] for line in out.splitlines() if re.search(pattern, line) and 'live-check.py' not in line]


def thread(port, who):
    return call(port, 'thread?with=' + urllib.parse.quote(who))


def answers(port):
    return [m for m in thread(port, 'mia.lin@example.com').get('messages', []) if m.get('kind') == 'a']


SOURCE = a.source
if SOURCE:
    APP = REPO
init = os.path.join(REPO if SOURCE else APP + '/Contents/Resources/core', 'coteam3', '__init__.py')
try:
    VERSION = tuple(int(x) for x in re.search(r"__version__ = '([\d.]+)'", open(init, encoding='utf-8').read()).group(1).split('.'))
except (OSError, AttributeError):
    sys.exit('live-check: no app at ' + APP)
CODES = VERSION >= (0, 1, 1)
if not SOURCE and (running(re.escape(APP) + '/Contents/MacOS/') or running(r'Co Team 3\.app/Contents/MacOS/Co Team 3$')):
    sys.exit('live-check: Co Team 3 is open. Quit it first: only one can be open at a time.')
os.makedirs(L + '/mia')
os.makedirs(L + '/mia-home/notes')
for name, body in NOTES.items():
    open(os.path.join(L, 'mia-home', 'notes', name), 'w', encoding='utf-8').write(body)
json.dump({'data_home': L + '/mia-home', 'local_dirs': [L + '/mia-home/notes']}, open(L + '/mia/config.json', 'w'))
json.dump({'reads': {k: k == 'localdocs' for k in ('claude', 'codex', 'cursor', 'notion', 'gmail', 'calendar', 'sheets', 'localdocs')},
           'tool': 'claude', 'models': {'claude': a.model}}, open(L + '/mia/local.json', 'w'))
open(L + '/marker', 'w').close()
time.sleep(1.1)

try:
    relay = 'http://127.0.0.1:%d' % RELAY
    bare = {'PATH': '/usr/bin:/bin', 'HOME': os.environ['HOME'], 'COTEAM3_KEYCHAIN': '0'}
    start([sys.executable, 'relay/server.py', '--dev', '--port', str(RELAY), '--data', L + '/relay'] + (['--invite-codes'] if CODES else []), L + '/relay.log')
    time.sleep(1)
    invite = json.loads(subprocess.run([sys.executable, 'relay/server.py', '--data', L + '/relay', '--new-codes', '1', '--json'], capture_output=True, text=True,
                                       cwd=REPO).stdout)[0] if CODES else ''
    start([sys.executable, 'run.py', '--no-open', '--port', str(ALEX), '--data', L + '/alex', '--relay', relay], L + '/alex.log', bare)
    # the app, with nothing of this terminal but HOME and a short search path, as the Finder starts it
    mia = 0
    if SOURCE:
        mia = ALEX + 1
        start([sys.executable, 'run.py', '--no-open', '--port', str(mia), '--data', L + '/mia', '--relay', relay], L + '/app.log', bare)
        time.sleep(2)
        open(L + '/shell.log', 'w').close()
        print('from source:', REPO, '(version %s)' % '.'.join(map(str, VERSION)))
    else:
        start([APP + '/Contents/MacOS/Co Team 3'], L + '/app.log',
              dict(bare, COTEAM3_DATA=L + '/mia', COTEAM3_RELAY=relay, COTEAM3_SHELL_LOG=L + '/shell.log'))
        for _ in range(80):
            time.sleep(0.5)
            got = re.findall(r'page is on port (\d+)', open(L + '/shell.log').read()) if os.path.exists(L + '/shell.log') else []
            if got:
                mia = int(got[-1])
                break
        if not mia:
            print(open(L + '/shell.log').read() if os.path.exists(L + '/shell.log') else '(no shell.log)', open(L + '/app.log').read()[-1500:])
            raise SystemExit('live-check: the app did not start its core')
        print('app:', APP, '(version %s)' % '.'.join(map(str, VERSION)))
        print('the core of the app runs with:', (running(r'core/run\.py') or ['?'])[0].split(None, 1)[1][:len(APP) + 40].replace(APP, '<app>'))
    print('the relay asks for an invitation code:', CODES)

    for port, mail, name in ((ALEX, 'alex.chen@example.com', 'Alex Chen'), (mia, 'mia.lin@example.com', 'Mia Lin')):
        call(port, 'login-start', {'email': mail})
        r = call(port, 'login-finish', {'code': code(mail)})
        call(port, 'name', {'name': name})
        if port == ALEX:
            if CODES:
                print('a team without a code:', call(ALEX, 'create-team', {'name': 'Release crew'}).get('said', '')[:80] or 'STARTED (it should not have)')
            made = call(ALEX, 'create-team', {'name': 'Release crew', 'code': invite})
            if not made.get('ok'):
                raise SystemExit('live-check: the team was not started: %s' % made)
            call(ALEX, 'invite', {'emails': ['mia.lin@example.com']})
        print('logged in:', name, json.dumps(r, ensure_ascii=False)[:60])
    time.sleep(6)
    st = call(mia, 'state')
    print('Mia in the app: stage %s, drafting tool %s %s' % (st.get('stage'), st.get('tool'), st.get('tool_model')))

    print('\nA. the owner confirms')
    call(ALEX, 'ask', {'to': 'mia.lin@example.com', 'text': '2.4 版本哪天上线？'})
    t0, zone = time.time(), None
    while time.time() - t0 < 240 and not zone:
        zs = [z for z in thread(mia, 'alex.chen@example.com').get('zones') or [] if not z['draft'].get('working')]
        zone = zs[0] if zs else None
        time.sleep(0.5)
    d = (zone or {}).get('draft') or {}
    print('  draft after %d s, %d lookups, not sure of %d: %s' % (time.time() - t0, len(d.get('calls') or []), len(d.get('unsure') or []),
                                                               (d.get('text') or '(none)').replace('\n', ' / ')[:160]))
    if d.get('text') and not d.get('failed'):
        call(mia, 'confirm', {'id': zone['conv'], 'kind': 'answered', 'text': d['text']})
        for _ in range(60):
            time.sleep(0.5)
            got = answers(ALEX)
            if got:
                ok['A'] = not got[-1].get('auto')
                print('  Alex received it, marked as %s' % ('sent by the agent' if got[-1].get('auto') else 'confirmed by its owner'))
                break

    print('\nB. the agent sends by itself')
    call(mia, 'confirm-first', {'on': False})
    time.sleep(5)
    before = len(answers(ALEX))
    call(ALEX, 'ask', {'to': 'mia.lin@example.com', 'text': '支付回调压测的 P99 延迟是多少？达标了吗？'})
    t0 = time.time()
    while time.time() - t0 < 240:
        got = answers(ALEX)
        if len(got) > before:
            ok['B'] = bool(got[-1].get('auto'))
            print('  after %d s Alex received: %s | marked as sent by the agent: %s' % (time.time() - t0, got[-1].get('text', '').replace('\n', ' / ')[:120], got[-1].get('auto')))
            break
        held = [z['draft'] for z in thread(mia, 'alex.chen@example.com').get('zones') or [] if not z['draft'].get('working')]
        if held:
            print('  kept for its owner (%s): %s' % (held[0].get('held'), held[0].get('unsure')))
            break
        time.sleep(0.5)

    time.sleep(2)
    print('\nnotifications:', *re.findall(r'notification: (.*)', open(L + '/shell.log').read()), sep='\n  ')
    if not SOURCE:
        changed = [c for c in subprocess.run(['find', APP, '-newer', L + '/marker'], capture_output=True, text=True).stdout.split('\n') if c]
        print('files written inside the app while it ran:', changed or 'none')
        seal = subprocess.run(['codesign', '--verify', '--deep', '--strict', APP], capture_output=True, text=True)
        print('the app\'s signature afterwards:', 'valid' if seal.returncode == 0 else seal.stderr.strip())
finally:
    for proc in procs:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except Exception:
            pass
    time.sleep(3)
    left = running(r'relay/server\.py --dev --port %d|run\.py --no-open --port (%d|%d)|%s/Contents/MacOS' % (RELAY, ALEX, ALEX + 1, re.escape(APP)))
    print('left running:', left or 'nothing')
    shutil.rmtree(L, ignore_errors=True)

print('\nlive-check:', 'A ' + ('ok' if ok['A'] else 'NOT ok') + ', B ' + ('ok' if ok['B'] else 'NOT ok'))
sys.exit(0 if all(ok.values()) else 1)
