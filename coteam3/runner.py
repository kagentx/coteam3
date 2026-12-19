"""One turn of the owner's own assistant (Claude Code, Codex, Cursor, Qwen Code, OpenCode or Pi): one question, in the session that answers this
colleague (resume: its id), or in a new one.

The assistant keeps what makes it the owner's (its memory and rules), but for this run it is connected to one tool
server only, the plugin's own read-only one (reader_server.py), and everything else it could reach is switched off.
So the assistants can look in exactly the same places, and none of them can change anything: the tools
themselves only read.

    Claude   only that server is loaded (--strict-mcp-config) and only its tools are allowed (permission mode
             dontAsk); files, commands and the web are refused.
    Codex    read-only sandbox; its own tool servers, apps, plugins, screen, browser and web search are switched
             off; the plugin's server is added with its tools approved.
    Cursor   ask mode; in the folder the session runs in, a permission file allows the plugin's server and denies
             the owner's other servers, commands and writing.
    Qwen     only that server is allowed (--allowed-mcp-server-names), its built-in tools are excluded; it reaches
             the server's tools through its own two (tool_search, tool_call), which refuse anything else.
    OpenCode the configuration of the run (OPENCODE_CONFIG_CONTENT) adds the server and denies every tool but its
             (permission "*": deny); denied tools are not offered to the model at all. --pure: no plugins.
    Pi       the server is said in the session's folder (.pi/mcp.json); --tools lets only its tools be offered.
    DSH      a patch for the run switches off every plugin that gives the model a tool (commands, files, the web,
             subagents, code it runs, the owner's other tool servers) and the ones that send sessions away, as the
             profile composes them now, its owner's own layer included; the server is inserted.
    Grok     its own tools are removed (--tools / --disallowed-tools), the web and subagents switched off; every tool
             server it would load (its own config, Claude Code's and Cursor's, plugins') is switched off by name in
             the session's folder, which it is told to trust, and only our server's tools are allowed: a call to any
             other ends the run.
The session is kept, so the next question of the same colleague goes on in it. It runs in a folder of the plugin's
own (sessions.Kept.workspace), and the plugin's reader leaves what was said there out of what it searches
(readers.ours): what one colleague was told is never found for another."""
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from . import lang, models

U = None                    # nothing counts what a draft cost yet (the plugin this came from had a usage page)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # where the package is: the tool server is started from here

SERVER = 'agent_team'
CLAUDE_REFUSED = ('Write', 'Edit', 'NotebookEdit', 'Bash', 'Read', 'Grep', 'Glob', 'WebFetch', 'WebSearch')
TOOL_WAIT = 120          # seconds one tool call may take
RUN_WAIT = 900           # seconds one draft may take, that question included
CODEX_OFF = ('apps', 'plugins', 'computer_use', 'in_app_browser', 'browser_use', 'browser_use_external')


def server_args(folder, home, log, every=False, only=None, vault=None):
    """The command that starts the tool server for one run. every: it offers all that can be read on this computer,
    whatever the switches. only: the tool names the server offers at most; the others are not there at all.
    The assistant starts it in an empty folder of its own, so where the package is, is said in the command.
    -I: it takes code from the package and from Python itself, not from the folder it is started in nor from the
    person's own Python setup. -B: it writes no compiled files (in the Mac app, the package is inside the app)."""
    start = 'import sys; sys.path.insert(0, %r); from coteam3.reader_server import main; main()' % ROOT
    return [sys.executable, '-I', '-B', '-c', start, '--folder', folder, '--home', home, '--log', log] + (
        ['--every'] if every else []) + (['--only', ','.join(only)] if only is not None else []) + (['--vault', vault] if vault else [])


class Stop:
    """A way to end the session that runs now: the question it works on was taken back. set() may come from another
    thread; the assistant and what it started (the tool server) are ended at once."""
    def __init__(self):
        self.event, self.proc = threading.Event(), None

    def set(self):
        self.event.set()
        _end(self.proc)

    def is_set(self):
        return self.event.is_set()


_now = threading.local()


@contextlib.contextmanager
def stoppable(stop):
    """The sessions started in this thread inside the block can be ended with stop.set()."""
    _now.stop = stop
    try:
        yield stop
    finally:
        _now.stop = None


def current():
    return getattr(_now, 'stop', None)


def _end(p):
    if p is not None and p.poll() is None:
        try:
            os.killpg(p.pid, signal.SIGKILL)        # its own group: the assistant and the tool server it started
        except OSError:
            pass


def _run(args, cwd, timeout, env=None, gave_up=None, stdin=None):
    """gave_up: given each line it prints, says why the assistant gave up ('' while it has not). Some keep running
    after an error (OpenCode, when its service refuses), so it is ended then and not waited for."""
    t0, stop = time.time(), current()
    try:
        p = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                             start_new_session=True, env=dict(os.environ, PWD=cwd, **(env or {})))
    except OSError as e:
        return -1, '', str(e), time.time() - t0
    if stop is not None:
        stop.proc = p
        if stop.is_set():               # taken back before it even started
            _end(p)
    if gave_up is not None:
        return _watched(p, timeout, gave_up, stop, t0)
    try:
        out, err = p.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        _end(p)
        p.communicate()
        return -1, '', lang.t('超过 {n} 秒没有做完', n=timeout), time.time() - t0
    if stop is not None and stop.is_set():
        return -2, '', lang.t('问题被收回，已经停下'), time.time() - t0
    return p.returncode, out, err, time.time() - t0


def _watched(p, timeout, gave_up, stop, t0):
    lines, errs, why = [], [], []

    def read_err():
        errs.append(p.stderr.read())
    t = threading.Thread(target=read_err, daemon=True)
    t.start()
    timer = threading.Timer(timeout, lambda: (why.append(lang.t('超过 {n} 秒没有做完', n=timeout)), _end(p)))
    timer.start()
    try:
        for line in p.stdout:
            lines.append(line)
            said = gave_up(line)
            if said:
                why.append(said)
                _end(p)
                break
    finally:
        timer.cancel()
    p.wait()
    t.join(5)
    if stop is not None and stop.is_set():
        return -2, '', lang.t('问题被收回，已经停下'), time.time() - t0
    if why:
        return -1, ''.join(lines), why[0], time.time() - t0
    return p.returncode, ''.join(lines), ''.join(errs), time.time() - t0


def _write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=1)


def _count(tool, model, tokens, usd=None):
    """Tokens and money of a call. Nothing counts them yet (U is None): kept so a usage page can be added."""
    if U is None:
        return
    who = U.current()
    U.record(tool, model, tokens, usd, feature_name=who if who != 'other' else 'agent-team')


def _out(text, secs, error='', denied=(), cost=None, session=''):
    """session: the id to go on in next time ('' when none is known)."""
    return {'text': text, 'denied': list(denied), 'cost': cost, 'seconds': secs, 'error': error, 'session': session or ''}


def claude(model, prompt, cwd, server, tools, timeout=RUN_WAIT, resume=''):
    cfg = os.path.join(cwd, 'mcp.json')
    _write(cfg, {'mcpServers': {SERVER: {'command': server[0], 'args': server[1:]}}})
    args = [models.exe('claude'), '-p', prompt, '--output-format', 'json'] + (['--resume', resume] if resume else []) + \
           ['--permission-mode', 'dontAsk', '--mcp-config', cfg, '--strict-mcp-config'] + (['--model', model] if model else []) + \
           ['--allowedTools'] + ['mcp__%s__%s' % (SERVER, t) for t in tools] + ['ToolSearch'] + ['--disallowedTools'] + list(CLAUDE_REFUSED)
    code, out, err, secs = _run(args, cwd, timeout, {'MCP_TOOL_TIMEOUT': str(TOOL_WAIT * 1000)})
    try:
        d = json.loads(out)
    except ValueError:
        return _out('', secs, (err or out or lang.t('没有拿到结果'))[-300:])
    if isinstance(d, dict) and U is not None:
        who = U.current()          # priced by the models that answered: with no model asked for, Claude Code's default
        U.record_claude(d, model, feature_name=who if who != 'other' else 'agent-team')
    denied = sorted({str(x.get('tool_name', '')).split('__')[-1] for x in d.get('permission_denials') or []})
    if not isinstance(d, dict):
        return _out('', secs, (err or out or lang.t('没有拿到结果'))[-300:])
    bad = d.get('is_error') or not d.get('result')
    return _out('' if d.get('is_error') else d.get('result') or '', secs,
                str(d.get('result') or d.get('subtype') or lang.t('没有拿到结果'))[:300] if bad else '', denied, d.get('total_cost_usd'),
                str(d.get('session_id') or ''))


def codex_lockdown(home):
    """Options that switch off what a Codex run could reach outside its sandbox: every tool server its config.toml
    defines (one that is not defined cannot be named: Codex then refuses the whole configuration), and the features
    that bring in apps, plugins, the screen and the browser."""
    try:
        with open(os.path.join(home, '.codex', 'config.toml'), encoding='utf-8') as f:
            names = re.findall(r'^\[mcp_servers\.([^\].\s]+)\]', f.read(), re.M)
    except OSError:
        names = []
    out = []
    for n in names:
        if n != SERVER:
            out += ['-c', 'mcp_servers.%s.enabled=false' % n]
    for feature in CODEX_OFF:
        out += ['--disable', feature]
    return out + ['-c', 'web_search="disabled"']


def codex_session(out):
    """The id of the session a `codex exec --json` run went on in, from its events."""
    for line in (out or '').splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get('type') == 'thread.started' and d.get('thread_id'):
            return str(d['thread_id'])
    return ''


def codex(model, prompt, cwd, server, home, timeout=RUN_WAIT, resume=''):
    fd, last = tempfile.mkstemp(suffix='.txt', dir=cwd)
    os.close(fd)
    try:
        ours = ['-c', 'mcp_servers.%s.command=%s' % (SERVER, json.dumps(server[0])),
                '-c', 'mcp_servers.%s.args=%s' % (SERVER, json.dumps(server[1:])),
                '-c', 'mcp_servers.%s.default_tools_approval_mode="approve"' % SERVER,
                '-c', 'mcp_servers.%s.tool_timeout_sec=%d' % (SERVER, TOOL_WAIT)]
        # `exec resume` takes neither --sandbox nor -C: the sandbox is said as configuration, and it runs in cwd anyway
        head = [models.exe('codex'), 'exec', 'resume', '-c', 'sandbox_mode="read-only"'] if resume else \
            [models.exe('codex'), 'exec', '--sandbox', 'read-only', '-C', cwd]
        args = head + ['--skip-git-repo-check', '--json', '-o', last] + codex_lockdown(home) + ours + \
            (['-m', model] if model else []) + ([resume] if resume else []) + [prompt]
        code, out, err, secs = _run(args, cwd, timeout)
        sid = codex_session(out) or resume
        if U is not None:
            _count('codex-cli', model, U.from_codex(out))
            out = U.codex_error(out) or ''      # the events themselves are no error message
        with open(last, encoding='utf-8', errors='replace') as f:
            text = f.read().strip()
    finally:
        try:
            os.remove(last)
        except OSError:
            pass
    return _out(text, secs, '' if code == 0 and text else (err or out or lang.t('没有拿到结果'))[-300:], session=sid if text else '')


def cursor_files(cwd, server, home):
    """In the folder the session runs in: the plugin's server, and a permission file that allows it and denies the
    owner's other servers, commands and writing."""
    try:
        with open(os.path.join(home, '.cursor', 'mcp.json'), encoding='utf-8') as f:
            others = [n for n in (json.load(f).get('mcpServers') or {}) if n != SERVER]
    except (OSError, ValueError, AttributeError):
        others = []
    _write(os.path.join(cwd, '.cursor', 'mcp.json'), {'mcpServers': {SERVER: {'command': server[0], 'args': server[1:]}}})
    perms = {'allow': ['Mcp(%s:*)' % SERVER], 'deny': ['Mcp(%s:*)' % n for n in others] + ['Shell(*)', 'Write(**)']}
    _write(os.path.join(cwd, '.cursor', 'cli.json'), {'permissions': perms})
    return perms


def cursor(model, prompt, cwd, server, home, timeout=RUN_WAIT, resume=''):
    cursor_files(cwd, server, home)
    args = [models.exe('cursor'), '-p', '--mode', 'ask', '--output-format', 'json', '--trust', '--approve-mcps', '--workspace', cwd] + \
           (['--resume', resume] if resume else []) + (['--model', model] if model else []) + [prompt]
    code, out, err, secs = _run(args, cwd, timeout)
    sid = ''
    try:
        d = json.loads((out or '').strip().splitlines()[-1] if (out or '').strip() else out)
        text, bad = str(d.get('result') or ''), bool(d.get('is_error'))
        sid = str(d.get('session_id') or '')
        if U is not None:
            _count('cursor-cli', model, U.from_cursor(d))
    except (ValueError, AttributeError):
        text, bad = '', True
    return _out(text, secs, '' if code == 0 and text and not bad else (err or out or lang.t('没有拿到结果'))[-300:], session=sid if text and not bad else '')


QWEN_OFF = ('run_shell_command', 'read_file', 'write_file', 'edit', 'web_fetch', 'web_search', 'agent', 'skill', 'glob',
            'grep_search', 'list_directory', 'read_many_files', 'save_memory', 'exit_plan_mode', 'lsp')


def qwen(model, prompt, cwd, server, tools, timeout=RUN_WAIT, resume=''):
    """A new session gets an id of ours (--session-id); going on is --resume with it."""
    mcp = {'mcpServers': {SERVER: {'command': server[0], 'args': server[1:], 'timeout': TOOL_WAIT * 1000, 'trust': False}}}
    sid = resume or str(uuid.uuid4())
    args = [models.exe('qwen'), '-p', prompt, '-o', 'json', '--mcp-config', json.dumps(mcp), '--allowed-mcp-server-names', SERVER,
            '--allowed-tools'] + ['mcp__%s__%s' % (SERVER, t) for t in tools] + \
           ['--approval-mode', 'default', '--core-tools', 'todo_write', '--exclude-tools', ','.join(QWEN_OFF)] + \
           (['-m', model] if model else []) + (['--resume', resume] if resume else ['--session-id', sid])
    settings = models._json(os.path.join(os.path.expanduser('~'), '.qwen', 'settings.json'))
    if not ((settings.get('security') or {}).get('auth') or {}).get('selectedType') and os.environ.get('OPENAI_API_KEY'):
        args += ['--auth-type', 'openai']       # a key in the environment, and no way of signing in chosen: it would refuse
    # it retries a refused request seven times, waiting longer each time; left "unattended", for hours
    code, out, err, secs = _run(args, cwd, timeout, {'QWEN_CODE_UNATTENDED_RETRY': '0'})
    try:
        d = json.loads(out)
        d = next((e for e in reversed(d if isinstance(d, list) else [d]) if isinstance(e, dict) and e.get('type') == 'result'), {})
    except ValueError:
        d = {}
    text, bad = str(d.get('result') or ''), bool(d.get('is_error')) or not d
    said = (d.get('error') or {}).get('message') if isinstance(d.get('error'), dict) else ''      # what it says went wrong, not a warning before it
    return _out('' if bad else text, secs, '' if text and not bad else (str(said or d.get('result') or '') or err or out or lang.t('没有拿到结果'))[-300:],
                session=str(d.get('session_id') or sid) if text and not bad else '')


# every tool OpenCode has of its own, denied by name too, on top of "*": a rule of its owner's for one of them
# (say "bash": "allow" in their own config) is then overruled by ours, whatever order the rules are read in
OPENCODE_OFF = ('bash', 'read', 'edit', 'write', 'patch', 'glob', 'grep', 'list', 'lsp', 'webfetch', 'websearch', 'codesearch',
                'task', 'skill', 'todowrite', 'todoread', 'external_directory', 'doom_loop')


def opencode_config(server):
    perms = {'*': 'deny'}
    perms.update({t: 'deny' for t in OPENCODE_OFF})
    perms[SERVER + '_*'] = 'allow'
    return {'mcp': {SERVER: {'type': 'local', 'command': list(server), 'enabled': True, 'timeout': TOOL_WAIT * 1000}},
            'permission': perms, 'share': 'disabled', 'autoupdate': False}


def _opencode_gave_up(line):
    try:
        e = json.loads(line)
    except ValueError:
        return ''
    if isinstance(e, dict) and e.get('type') == 'error':
        err = e.get('error')
        msg = (err.get('data') or {}).get('message') or err.get('name') if isinstance(err, dict) else err
        return str(msg or lang.t('助手出错了'))[:300]
    return ''


def opencode(model, prompt, cwd, server, timeout=RUN_WAIT, resume=''):
    args = [models.exe('opencode'), 'run', prompt, '--format', 'json', '--pure'] + (['-m', model] if model else []) + \
           (['--session', resume] if resume else [])
    env = {'OPENCODE_CONFIG_CONTENT': json.dumps(opencode_config(server)), 'OPENCODE_DISABLE_CLAUDE_CODE': '1',
           'OPENCODE_DISABLE_AUTOUPDATE': '1'}
    code, out, err, secs = _run(args, cwd, timeout, env, gave_up=_opencode_gave_up)
    sid, said = '', []
    for line in (out or '').splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        sid = e.get('sessionID') or sid
        if e.get('type') == 'tool_use':
            said = []                   # what it said before looking things up is not the answer
        elif e.get('type') == 'text':
            said.append(str((e.get('part') or {}).get('text') or ''))
    text = ''.join(said).strip()
    ok = code == 0 and text
    return _out(text if ok else '', secs, '' if ok else (err or out or lang.t('没有拿到结果'))[-300:], session=sid if ok else '')


def pi_files(cwd, server):
    _write(os.path.join(cwd, '.pi', 'mcp.json'), {'mcpServers': {SERVER: {'command': server[0], 'args': server[1:], 'exposure': 'direct'}}})
    return os.path.join(cwd, 'pi-sessions')


def pi(model, prompt, cwd, server, timeout=RUN_WAIT, resume=''):
    """Its sessions are kept in the session's own folder. Asked to go on in one that is not there, Pi would start a
    new one under that id without a word: so that is checked first, and said like any session that cannot go on."""
    where = pi_files(cwd, server)
    if resume and not any(f.endswith('_%s.jsonl' % resume) for f in (os.listdir(where) if os.path.isdir(where) else ())):
        return _out('', 0, lang.t('这个会话已经不在了'), session='')
    sid = resume or str(uuid.uuid4())
    args = [models.exe('pi'), '-p', prompt, '--mode', 'json', '--approve', '--tools', 'mcp__%s__*' % SERVER, '-ns', '-np',
            '--session-dir', where, '--session-id', sid, '--offline'] + (['--model', model] if model else [])
    code, out, err, secs = _run(args, cwd, timeout)
    last = {}
    for line in (out or '').splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get('type') == 'agent_end':
            said = [m for m in e.get('messages') or [] if isinstance(m, dict) and m.get('role') == 'assistant']
            last = said[-1] if said else {}
    text = ''.join(str(p.get('text') or '') for p in last.get('content') or [] if isinstance(p, dict) and p.get('type') == 'text').strip()
    bad = last.get('stopReason') in ('error', 'aborted') or not text
    return _out('' if bad else text, secs, (str(last.get('errorMessage') or '') or err or out or lang.t('没有拿到结果'))[-300:] if bad else '',
                session=sid if not bad else '')


# DSH: what a plugin's package name says it gives the model, or does besides (sending sessions away); the few that
# only run the tools that are left are kept
DSH_KEEP = ('dsh-tool-executor-native', 'dsh-tool-call-timeout-policy', 'dsh-compaction-tool-result-pruner',
            'dsh-agent-tool-presentation', 'dsh-repeat-tool-reminder')
DSH_OFF = re.compile(r'tool-|mcp|web|ptc|subagent|agent-team|workflow|skill|computer-use|cua|session-log|telemetry|otel'
                     r'|remote-access|api-gateway|terminal|plugin-manager')


def dsh_patch(composed, cwd, server):
    """The patch for one run, from the profile as `dsh --dump-config` composes it (its own layers and its owner's)."""
    lines = []
    for pid, name in re.findall(r"^\s*- id: (\S+)\n\s+name: '?([^'\n]+)'?", composed or '', re.M):
        short = name.split('/', 1)[-1]
        if DSH_OFF.search(short) and not short.startswith(DSH_KEEP):
            lines += ['- id: %s' % pid, '  disabled: true']
    lines += ['- insert:', '    - id: coteam3-agent-team', "      name: '@deepseek-ai/dsh-mcp-client'", '      config:',
              '        serverName: %s' % SERVER, '        transport: stdio', '        command: %s' % json.dumps(server[0]),
              '        args: %s' % json.dumps(server[1:]), '        env: {}', '        cwd: %s' % json.dumps(cwd),
              '        toolCallTimeoutMs: %d' % (TOOL_WAIT * 1000)]
    return '\n'.join(lines) + '\n'


def dsh(model, prompt, cwd, server, timeout=RUN_WAIT, resume=''):
    """The question goes in on stdin. An unknown session is an error, so a session that is gone is said as one."""
    code, composed, err, _ = _run([models.exe('dsh'), '--profile', 'headless', '--dump-config'], cwd, 60)
    if code != 0 or '- id:' not in (composed or ''):
        return _out('', 0, (err or lang.t('读不到 DSH 的配置'))[-300:])
    patch = os.path.join(cwd, 'coteam3-dsh.patch.yml')
    with open(patch, 'w', encoding='utf-8') as f:
        f.write(dsh_patch(composed, cwd, server))
    args = [models.exe('dsh'), '--profile', 'headless', '--patch', patch, '--json', '--permission-mode', 'read-only',
            '--approval-policy', 'never'] + (['--session-id', resume] if resume else []) + ['-']
    code, out, err, secs = _run(args, cwd, timeout, stdin=prompt)
    end, sid = {}, ''
    for line in (out or '').splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            sid = e.get('sessionId') or sid
            if e.get('type') == 'final':
                end = e
    reason = end.get('reason') or {}
    text = str(end.get('text') or '').strip() if reason.get('kind') == 'completed' else ''
    why = str((reason.get('error') or {}).get('message') or '') if isinstance(reason.get('error'), dict) else ''
    return _out(text, secs, '' if text else (why or err or out or lang.t('没有拿到结果'))[-300:], session=sid if text else '')


GROK_DENY = ('Bash', 'Edit', 'Write', 'WebFetch')


def grok_home():
    return os.environ.get('GROK_HOME') or os.path.join(os.path.expanduser('~'), '.grok')


def grok_trust(folder):
    """Grok loads the tool servers said in a folder only when the folder is trusted (its own list of them). The folder
    the session runs in is the program's own, and what is said there is written by it."""
    path = os.path.join(grok_home(), 'trusted_folders.toml')
    try:
        with open(path, encoding='utf-8') as f:
            have = f.read()
    except OSError:
        have = ''
    add = [p for p in dict.fromkeys([folder, os.path.realpath(folder)]) if '[folders.%s]' % json.dumps(p) not in have]
    if add:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'a', encoding='utf-8') as f:
            f.write(''.join('\n[folders.%s]\ntrusted = true\ndecided_at = %d\n' % (json.dumps(p), time.time()) for p in add))


def grok_files(cwd, server, others):
    _write_text(os.path.join(cwd, '.grok', 'config.toml'),
                '[mcp_servers.%s]\ncommand = %s\nargs = %s\ntool_timeout_sec = %d\n\n' % (SERVER, json.dumps(server[0]), json.dumps(server[1:]), TOOL_WAIT) +
                ''.join('[mcp_servers.%s]\ncommand = "/usr/bin/false"\nenabled = false\n\n' % json.dumps(n) for n in others if n != SERVER))


def grok(model, prompt, cwd, server, timeout=RUN_WAIT, resume=''):
    grok_trust(cwd)
    grok_files(cwd, server, [])
    code, out, err, _ = _run([models.exe('grok'), 'inspect', '--json'], cwd, 60)
    try:
        others = [m['name'] for m in json.loads(out)['mcpServers'] if isinstance(m, dict) and m.get('name')]
    except (ValueError, KeyError, TypeError):
        return _out('', 0, lang.t('读不到 Grok 会加载哪些工具服务器'))
    grok_files(cwd, server, others)
    args = [models.exe('grok'), '-p', prompt, '--output-format', 'json', '--tools', 'todo_write', '--disallowed-tools', 'todo_write,Agent',
            '--disable-web-search', '--no-subagents', '--no-plan', '--permission-mode', 'dontAsk', '--allow', 'MCPTool(%s__*)' % SERVER] + \
           [x for d in GROK_DENY for x in ('--deny', d)] + (['-m', model] if model else []) + (['--resume', resume] if resume else [])
    code, out, err, secs = _run(args, cwd, timeout)
    try:
        d = json.loads(out)
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    text = str(d.get('text') or '').strip() if d.get('stopReason') in ('end_turn', 'max_tokens') else ''
    why = lang.t('助手想用不允许的工具，这一轮被停下了') if d.get('stopReason') == 'cancelled' else ''
    return _out(text, secs, '' if text else (why or err or out or lang.t('没有拿到结果'))[-300:], session=str(d.get('sessionId') or '') if text else '')


def _write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def calls(log):
    """What the session looked up, from the tool server's log: [{'tool', 'what', 'failed'}]."""
    out = []
    try:
        with open(log, encoding='utf-8') as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                out.append({'tool': d.get('tool', ''), 'what': d.get('what', ''), 'failed': bool(d.get('failed'))})
    except OSError:
        pass
    return out
