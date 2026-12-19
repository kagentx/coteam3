"""Which assistants are on this computer and which models each can use, read every time from the assistants' own
configuration, so a switch made elsewhere (AIS Switch, cc-switch, a login) shows at once.

    Claude   ~/.claude/settings.json: `model` and `env`. With a proxy (ANTHROPIC_BASE_URL) the models are the ones
             the proxy's settings name; without one, Claude's own aliases.
    Codex    ~/.codex/config.toml: `model`, `model_provider`, and the catalogue `model_catalog_json` points to
             (AIS Switch writes one), then ~/.codex/models_cache.json.
    Cursor   has no list in a file: `cursor-agent --list-models`, kept for ten minutes; ~/.cursor/cli-config.json
             when the command does not answer.

Every list starts with '' : the assistant's own default, whatever it is at the time."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from . import lang

# The assistants that can write the drafts. Only ones that were shown, on a computer, to be held to this program's
# read-only tools are here (a model told to read a file, run a command, go on the web or use another of its owner's
# tool servers was refused each time). tests/test_session.py and tests/test_tools.py check the options that do it.
#   label, by: its name, and who makes it and with what account it runs (said on the page)
#   exe: the command;  install: the maker's own one-line installer ('' none);  needs: what the installer needs first
#   link: where its maker says how to install it;  login: what is run in a terminal to sign in;  then: what to type
#   in it after that;  key: how to use a key of one's own instead (the owner sets it; this program never sees it)
#   (by and then are said in its owner's language where they are shown: shown)
REGISTRY = (
    ('claude', {'label': 'Claude Code', 'by': lang.N_('Anthropic 出的，用你的 Claude 账号或 API 密钥'), 'exe': 'claude',
                'install': 'curl -fsSL https://claude.ai/install.sh | bash', 'link': 'https://code.claude.com/docs/en/setup',
                'login': 'claude auth login', 'then': '', 'key': 'ANTHROPIC_API_KEY'}),
    ('codex', {'label': 'Codex', 'by': lang.N_('OpenAI 出的，用你的 ChatGPT 账号或 API 密钥'), 'exe': 'codex',
               'install': 'npm install -g @openai/codex', 'needs': 'npm', 'link': 'https://developers.openai.com/codex/cli',
               'login': 'codex login', 'then': '', 'key': 'OPENAI_API_KEY'}),
    ('cursor', {'label': 'Cursor', 'by': lang.N_('Cursor 的命令行版，用你的 Cursor 账号'), 'exe': 'cursor-agent',
                'install': 'curl https://cursor.com/install -fsS | bash', 'link': 'https://cursor.com/cli',
                'login': 'cursor-agent login', 'then': '', 'key': 'CURSOR_API_KEY'}),
    ('qwen', {'label': 'Qwen Code', 'by': lang.N_('阿里通义出的，用你的通义账号或兼容 OpenAI 的 API 密钥'), 'exe': 'qwen',
              'install': 'curl -fsSL https://qwen-code-assets.oss-cn-hangzhou.aliyuncs.com/installation/install-qwen-standalone.sh | bash',
              'link': 'https://github.com/QwenLM/qwen-code', 'login': 'qwen', 'then': lang.N_('进去后输入 /auth，选一种登录方式'), 'key': 'OPENAI_API_KEY'}),
    ('opencode', {'label': 'OpenCode', 'by': lang.N_('开源，可接多家模型服务，用你在 OpenCode 里登录的账号'), 'exe': 'opencode',
                  'install': 'curl -fsSL https://opencode.ai/install | bash', 'link': 'https://opencode.ai/docs/',
                  'login': 'opencode auth login', 'then': '', 'key': ''}),
    ('dsh', {'label': 'DSH', 'by': lang.N_('DeepSeek 出的（预览版），用你的 DeepSeek API 密钥'), 'exe': 'dsh',
             'install': 'npm install -g @deepseek-ai/dsh@latest', 'needs': 'npm', 'link': 'https://github.com/deepseek-ai/deepseek-harness',
             'login': 'dsh web', 'then': lang.N_('会在浏览器里打开 DSH，到「模型」页填 DeepSeek 的 API 密钥'), 'key': 'DEEPSEEK_API_KEY'}),
    ('grok', {'label': 'Grok Build', 'by': lang.N_('xAI 出的，用你的 Grok 账号或 xAI API 密钥'), 'exe': 'grok',
              'install': 'curl -fsSL https://x.ai/cli/install.sh | bash', 'link': 'https://github.com/xai-org/grok-build',
              'login': 'grok login', 'then': '', 'key': 'XAI_API_KEY'}),
    ('pi', {'label': 'Pi', 'by': lang.N_('开源，轻量，用你在 Pi 里登录的模型服务'), 'exe': 'pi',
            'install': 'curl -fsSL https://pi.dev/install.sh | sh', 'link': 'https://pi.dev',
            'login': 'pi', 'then': lang.N_('进去后输入 /login，选一家模型服务登录'), 'key': ''}),
)
INFO = dict(REGISTRY)
TOOLS = tuple(t for t, _ in REGISTRY)
EXE = {t: i['exe'] for t, i in REGISTRY}
LABEL = {t: i['label'] for t, i in REGISTRY}
CLAUDE_ALIASES = ('opus', 'fable', 'sonnet', 'haiku')
CLAUDE_ENV = ('ANTHROPIC_MODEL', 'ANTHROPIC_DEFAULT_OPUS_MODEL', 'ANTHROPIC_DEFAULT_SONNET_MODEL',
              'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'ANTHROPIC_SMALL_FAST_MODEL')
_cursor = {'at': 0, 'value': None}


def exe(tool):
    return shutil.which(EXE[tool]) or ''


# where the tools, and what they need (node, bun), are usually installed, under the home folder and outside it
USUAL = ('.local/bin', '.claude/local', '.opencode/bin', '.pi/agent/bin', '.grok/bin', '.cargo/bin', '.npm-global/bin', '.bun/bin', '.volta/bin', 'bin')
USUAL_ROOT = ('/opt/homebrew/bin', '/usr/local/bin')


def wider_path(current, shell, home):
    """The search path a program started from the Finder should have: its own (which is short: /usr/bin:/bin...),
    then what its owner's shell has, then the usual places. Each folder once, in that order."""
    out = []
    for d in (current or '').split(os.pathsep) + (shell or '').split(os.pathsep) + [os.path.join(home, u) for u in USUAL] + list(USUAL_ROOT):
        if d and d not in out:
            out.append(d)
    return os.pathsep.join(out)


# what the three tools are set up with in a terminal and need here too: where their service is, how it is reached
# (the newer tools reach many services, each with its own key: every *_API_KEY and *_BASE_URL is carried)
CARRIED = re.compile(r'^(ANTHROPIC_\w+|OPENAI_\w+|CODEX_HOME|CURSOR_API_KEY|CLAUDE_CODE_USE_(BEDROCK|VERTEX)|CLAUDE_CONFIG_DIR|AWS_(PROFILE|REGION)'
                     r'|[A-Z0-9_]+_API_KEY|[A-Z0-9_]+_BASE_URL|BAILIAN_\w+|DASHSCOPE_\w+|QWEN_HOME|OPENCODE_CONFIG|PI_CODING_AGENT_DIR|DSH_HOME|GROK_HOME'
                     r'|(HTTPS?|ALL|NO)_PROXY|(https?|all|no)_proxy|LANG|LC_ALL)$')


def shell_env(timeout=8):
    """The environment as its owner's shell sets it up when they open a terminal: {name: value}, or {} when the
    shell does not answer. The shell is started the way a terminal starts it (login, interactive), so what
    ~/.zshrc sets counts; what it prints besides is ignored."""
    shell = os.environ.get('SHELL') or '/bin/zsh'
    try:
        r = subprocess.run([shell, '-ilc', 'printf __ENV__; env -0; printf __ENV__'], capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, start_new_session=True)
    except (OSError, subprocess.SubprocessError):
        return {}
    found = re.search(rb'__ENV__(.*)__ENV__', r.stdout or b'', re.S)
    out = {}
    for item in (found.group(1).split(b'\0') if found else []):
        name, eq, value = item.decode('utf-8', 'replace').partition('=')
        if eq and name:
            out[name] = value
    return out


def shell_path(timeout=8):
    return shell_env(timeout).get('PATH', '')


def fix_env():
    """Called once when the program starts. Started from a terminal this changes nothing that matters. Started from
    the Finder (the Mac app) a program gets next to nothing, and the tools would not work:
      - the search path is short, so `claude`, `codex` and `cursor-agent` are not found: widened (wider_path);
      - who the user is may not be said, and Claude Code then cannot read its own login: said;
      - what a terminal sets for the tools (a proxy, another address of the service) is missing: carried over,
        where it is not set here already. Nothing else of the shell's is taken."""
    import pwd
    try:
        me = pwd.getpwuid(os.getuid())
        for name, value in (('USER', me.pw_name), ('LOGNAME', me.pw_name), ('HOME', me.pw_dir)):
            os.environ.setdefault(name, value)
    except KeyError:
        pass
    shell = shell_env()
    for name, value in shell.items():
        if CARRIED.match(name):
            os.environ.setdefault(name, value)
    os.environ['PATH'] = wider_path(os.environ.get('PATH', ''), shell.get('PATH', ''), os.path.expanduser('~'))
    return os.environ['PATH']


fix_path = fix_env


def _json(path):
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _uniq(pairs):
    seen, out = set(), []
    for mid, name in pairs:
        if isinstance(mid, str) and mid and mid not in seen:
            seen.add(mid)
            out.append({'id': mid, 'name': name or mid})
    return out


_SAID = {}         # a line of a models list as it was said -> (the sentence, its parts): to say it again (shown)


def _named(mid, text, **kw):
    """A line of the models list that is said in words: in its owner's language, said again in the one of the moment
    it is shown (shown), as the list is kept a while."""
    name = lang.t(text, **kw)
    if len(_SAID) < 500:
        _SAID[name] = (text, kw)
    return {'id': mid, 'name': name}


def _proxy_name(url, name=''):
    if name:
        return name
    host = re.sub(r'^https?://', '', url or '').split('/')[0]
    return lang.t('代理 {host}', host=host) if host else ''


# What each of Claude Code's short names stands for now (and '' what it uses when none is said): it has no command that
# lists its models, but it says, after answering, which model answered. So each is asked one short thing, once a day
# (sooner again when it did not answer), behind the page. KEPT: the file it is kept in (the app sets it).
CLAUDE_FOR = 86400
CLAUDE_AGAIN = 3600
KEPT = {'path': None}
_claude_seen = {}
_claude_busy = threading.Lock()


def model_name(mid):
    """claude-opus-5-5 -> Opus 5.5; what is not one of those, as it is."""
    m = re.match(r'^claude-([a-z]+)-(\d+)(?:-(\d+))?(?:-\d{8})?(\[.*\])?$', mid or '')
    return '%s %s%s' % (m.group(1).capitalize(), m.group(2), '.' + m.group(3) if m.group(3) else '') if m else (mid or '')


def _claude_kept():
    if not _claude_seen and KEPT['path']:
        _claude_seen.update(_json(KEPT['path']))
    return _claude_seen


def claude_answered(out):
    """The model that answered, from `claude -p --output-format json`: the one that took in the most (a smaller one may
    help on the side). '' when it did not answer."""
    try:
        d = json.loads(out[out.index('{'):out.rindex('}') + 1])
    except ValueError:
        return ''
    used = d.get('modelUsage') if isinstance(d, dict) and not d.get('is_error') else None
    if not isinstance(used, dict) or not used:
        return ''
    return max(used, key=lambda k: (used[k] or {}).get('inputTokens', 0) if isinstance(used[k], dict) else 0)


def _claude_ask(alias):
    # always the same folder (Claude Code keeps an empty one of its own for each folder it is started in)
    cwd = os.path.join(os.path.dirname(KEPT['path']), 'model-check') if KEPT['path'] else tempfile.gettempdir()
    os.makedirs(cwd, exist_ok=True)
    try:
        r = subprocess.run([exe('claude'), '-p', '只回复：1', '--output-format', 'json', '--no-session-persistence', '--tools', '',      # zh-only: said to the assistant
                            '--strict-mcp-config'] + (['--model', alias] if alias else []),
                           capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL, cwd=cwd)
        return claude_answered(r.stdout or '')
    except (OSError, subprocess.SubprocessError):
        return ''


def claude_due(now=None):
    """The short names whose model is not known, or was found out too long ago."""
    now, seen = now or time.time(), _claude_kept()
    return [a for a in ('',) + CLAUDE_ALIASES
            if not seen.get(a) or now - seen[a].get('at', 0) > (CLAUDE_FOR if seen[a].get('model') else CLAUDE_AGAIN)]


def claude_look(ask=None):
    """Find out, one after another, what the short names that are due stand for (in the thread that calls it)."""
    if not _claude_busy.acquire(blocking=False):
        return
    try:
        for alias in claude_due():
            mid = (ask or _claude_ask)(alias)
            _claude_seen[alias] = {'model': mid, 'at': time.time()}
        if KEPT['path']:
            try:
                with open(KEPT['path'], 'w', encoding='utf-8') as f:
                    json.dump(_claude_seen, f)
            except OSError:
                pass
    finally:
        _claude_busy.release()


def claude_models(seen=None):
    """The list without a proxy: its default first, then each short name with the model it stands for now. One that
    did not answer while the default did is one the account cannot use (off); when none answered, nothing is said."""
    seen = _claude_kept() if seen is None else seen
    default = (seen.get('') or {}).get('model', '')
    out = [_named('', lang.N_('默认（现在是 {model}）'), model=model_name(default)) if default else _named('', lang.N_('默认'))]
    for a in CLAUDE_ALIASES:
        got = seen.get(a) or {}
        if got.get('model'):
            out.append({'id': a, 'name': model_name(got['model'])})
        elif got and default:
            out.append(dict(_named(a, lang.N_('{model}（你的账号用不了）'), model=a.capitalize()), off=True))
        else:
            out.append(_named(a, lang.N_('{model}（正在确认版本）'), model=a.capitalize()))
    return out


def claude(home):
    env = {}
    for name in ('settings.json', 'settings.local.json'):
        s = _json(os.path.join(home, '.claude', name))
        env.update({k: v for k, v in (s.get('env') or {}).items() if isinstance(v, str)})
        if isinstance(s.get('model'), str):
            env['_model'] = s['model']
    proxy = env.get('ANTHROPIC_BASE_URL') or os.environ.get('ANTHROPIC_BASE_URL', '')
    if 'api.anthropic.com' in proxy:            # Anthropic itself, written out: not a proxy
        proxy = ''
    default = env.get('_model') or env.get('ANTHROPIC_MODEL') or ''
    if not proxy:                       # Anthropic's own models, by the short names (its default follows its settings)
        return {'default': default, 'models': claude_models(), 'via': ''}
    named = [(env.get(k), '') for k in CLAUDE_ENV] + [(env.get('_model'), '')]
    models = _uniq(named) + [_named(a, lang.N_('{model}（自动用最新版）'), model=a) for a in CLAUDE_ALIASES
                             if a not in {m['id'] for m in _uniq(named)}]
    return {'default': default, 'models': models, 'via': _proxy_name(proxy) if proxy else ''}


def _toml(path):
    """The few things needed from Codex's config.toml: top-level strings, and the providers' names and addresses."""
    try:
        import tomllib
        with open(path, 'rb') as f:
            return tomllib.load(f)
    except ImportError:
        pass
    except (OSError, ValueError):
        return {}
    out, table = {}, None
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                m = re.match(r'\s*\[([^\]]+)\]', line)
                if m:
                    table = m.group(1).strip()
                    continue
                m = re.match(r'\s*([\w-]+)\s*=\s*"([^"]*)"', line)
                if not m:
                    continue
                if table is None:
                    out[m.group(1)] = m.group(2)
                elif table.startswith('model_providers.'):
                    out.setdefault('model_providers', {}).setdefault(table.split('.', 1)[1], {})[m.group(1)] = m.group(2)
    except OSError:
        return {}
    return out


def codex(home):
    cfg = _toml(os.path.join(home, '.codex', 'config.toml'))
    default = cfg.get('model') if isinstance(cfg.get('model'), str) else ''
    provider = cfg.get('model_provider') if isinstance(cfg.get('model_provider'), str) else ''
    p = (cfg.get('model_providers') or {}).get(provider) or {}
    pairs = [(default, '')]
    files = [cfg.get('model_catalog_json'), os.path.join(home, '.codex', 'models_cache.json')]
    for path in files:
        if not isinstance(path, str):
            continue
        for m in _json(os.path.expanduser(path)).get('models') or []:
            if isinstance(m, dict) and m.get('visibility', 'list') != 'hide':
                pairs.append((m.get('slug') or m.get('id'), m.get('display_name') or ''))
    via = _proxy_name(p.get('base_url', ''), p.get('name', '')) if provider and provider != 'openai' else ''
    return {'default': default, 'models': _uniq(pairs), 'via': via}


def cursor(home, now=None):
    now = now or time.time()
    if _cursor['value'] is None or now - _cursor['at'] > 600:
        pairs, default, path = [], '', exe('cursor')
        if path:
            try:
                r = subprocess.run([path, '--list-models'], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
                for line in r.stdout.splitlines():
                    m = re.match(r'\s*([\w.\-\[\]=,]+) - (.+?)(\s+\(([^)]*)\))?\s*$', line)
                    if m:
                        pairs.append((m.group(1), m.group(2)))
                        if 'current' in (m.group(4) or ''):
                            default = m.group(1)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if not pairs:                       # the command did not answer: what the configuration remembers
            c = _json(os.path.join(home, '.cursor', 'cli-config.json'))
            mid = (c.get('model') or {}).get('displayModelId') if isinstance(c.get('model'), dict) else ''
            default = mid or ''
            pairs = [(mid, (c.get('model') or {}).get('displayName', '') if mid else '')]
            pairs += [(h, '') for h in c.get('modelSelectionHistory') or [] if isinstance(h, str) and h != 'default']
        _cursor.update(at=now, value={'default': default, 'models': _uniq(pairs), 'via': ''})
    return _cursor['value']


# how its owner signs an assistant in, from a terminal: said on the page beside one that is installed and not signed in
def sign_in(tool):
    i = INFO[tool]
    if i['then']:
        return lang.t('打开「终端」，输入 {login} 回车，{then}', login=i['login'], then=lang.t(i['then']))
    return lang.t('打开「终端」，输入 {login} 回车，按提示登录', login=i['login'])


SIGN_IN = {t: sign_in(t) for t in TOOLS}


def shown(x):
    """What the page is given of one assistant (one, or what is known before it was looked at), with its words in its
    owner's language of now: it may have been looked at a while ago, in another one."""
    t = x.get('tool')
    out = dict(x, by=lang.t(x.get('by') or ''), then=lang.t(x.get('then') or ''))
    if t in INFO:
        out['sign_in'] = sign_in(t)
    out['models'] = [dict(m, name=lang.t(_SAID[m['name']][0], **_SAID[m['name']][1])) if m.get('name') in _SAID else m
                     for m in x.get('models') or []]
    return out
KEYS = {'claude': ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX'),
        'codex': ('OPENAI_API_KEY',), 'cursor': ('CURSOR_API_KEY',),
        # (an OpenRouter key alone is not enough for Qwen: it needs the address said, and a way of signing in chosen)
        'qwen': ('OPENAI_API_KEY', 'BAILIAN_CODING_PLAN_API_KEY', 'BAILIAN_TOKEN_PLAN_API_KEY', 'DASHSCOPE_API_KEY'),
        'opencode': (), 'pi': (), 'dsh': ('DEEPSEEK_API_KEY',), 'grok': ('XAI_API_KEY',)}
ANSI = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
_kept = {}


def _said(args, timeout=12):
    """(how it ended, what it printed) of one of the assistants' own commands; (None, '') when it did not run."""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, ANSI.sub('', (r.stdout or '') + (r.stderr or ''))
    except (OSError, subprocess.SubprocessError):
        return None, ''


def _for_a_while(name, fn, now=None):
    """What fn() returns, asked again after ten minutes at the most (the tools' own model lists, which take a moment)."""
    now = now or time.time()
    k = _kept.get(name)
    if k is None or now - k[0] > 600:
        k = _kept[name] = (now, fn())
    return k[1]


def qwen(home):
    """Qwen Code: ~/.qwen/settings.json names the model, and the models of the services it was set up with."""
    s = _json(os.path.join(home, '.qwen', 'settings.json'))
    m = s.get('model')
    default = (m.get('name') if isinstance(m, dict) else m if isinstance(m, str) else '') or os.environ.get('OPENAI_MODEL', '')
    pairs = [(default, '')]
    for group in (s.get('modelProviders') or {}).values() if isinstance(s.get('modelProviders'), dict) else ():
        for x in group if isinstance(group, list) else ():
            if isinstance(x, dict):
                pairs.append((x.get('id'), x.get('name') or ''))
    return {'default': default or '', 'models': _uniq(pairs), 'via': ''}


def _opencode_models():
    code, out = _said([exe('opencode'), 'models'], timeout=30)
    return [line.strip() for line in out.splitlines() if re.match(r'^[\w.-]+/\S+$', line.strip())] if code == 0 else None


def opencode(home):
    """OpenCode: `opencode models` lists provider/model for every service it can reach; its own config names one."""
    c = {}
    for name in ('opencode.json', 'opencode.jsonc', 'config.json'):
        c = c or _jsonc(os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.join(home, '.config'), 'opencode', name))
    default = c.get('model') if isinstance(c.get('model'), str) else ''
    listed = _for_a_while('opencode', _opencode_models) or []
    return {'default': default, 'models': _uniq([(default, '')] + [(m, '') for m in listed[:80]]), 'via': ''}


def _pi_models():
    """[provider/model] Pi can use now (it lists only the services it has a key or a login for), or None when the
    command did not answer."""
    code, out = _said([exe('pi'), '--list-models', '--offline'], timeout=30)
    if code is None:
        return None
    rows = [line.split() for line in out.splitlines()]
    return ['%s/%s' % (r[0], r[1]) for r in rows if len(r) >= 2 and r[0] != 'provider' and not r[0].endswith(':')]


def pi(home):
    s = _json(os.path.join(os.environ.get('PI_CODING_AGENT_DIR') or os.path.join(home, '.pi', 'agent'), 'settings.json'))
    default = '%s/%s' % (s['defaultProvider'], s['defaultModel']) if s.get('defaultProvider') and s.get('defaultModel') else ''
    listed = _for_a_while('pi', _pi_models) or []
    return {'default': default, 'models': _uniq([(default, '')] + [(m, m.split('/', 1)[1].lstrip('~')) for m in listed[:80]]), 'via': ''}


def dsh_home(home):
    return os.environ.get('DSH_HOME') or os.path.join(home, '.dsh')


def dsh(home):
    """DSH: the model its settings name (agent-default-model: provider and model). It has no list of its own to ask."""
    try:
        with open(os.path.join(dsh_home(home), 'settings.yaml'), encoding='utf-8') as f:
            text = f.read()
    except OSError:
        text = ''
    part = re.search(r'^agent-default-model:\s*\n((?:[ \t]+.*\n?)*)', text, re.M)
    got = dict(re.findall(r'^\s+(provider|model):\s*(\S+)', part.group(1), re.M)) if part else {}
    default = '%s/%s' % (got['provider'], got['model']) if got.get('provider') and got.get('model') else ''
    return {'default': default, 'models': _uniq([(default, '')]), 'via': ''}


def _grok_models():
    """(signed in, default, [models]) from `grok models`; (None, '', []) when it did not answer."""
    code, out = _said([exe('grok'), 'models'], timeout=30)
    if code is None or not out.strip():
        return None, '', []
    if 'not authenticated' in out.lower():
        return False, '', []
    found = re.findall(r'^\s*[*-]\s+(\S+)(\s+\(default\))?', out, re.M)
    return True, next((m for m, d in found if d), ''), [m for m, _ in found]


def grok(home):
    signed, default, listed = _for_a_while('grok', _grok_models)
    return {'default': default, 'models': _uniq([(m, '') for m in listed]), 'via': ''}


def _jsonc(path):
    """JSON with // comments and trailing commas (OpenCode's config may be written so)."""
    try:
        with open(path, encoding='utf-8') as f:
            text = f.read()
    except OSError:
        return {}
    text = re.sub(r'(?m)^\s*//.*$', '', text)
    text = re.sub(r',(\s*[}\]])', r'\1', text)
    try:
        d = json.loads(text)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def status(tool, home):
    """(signed in, the account it says it is signed in with ('' when it does not say)). Signed in: True, False
    (installed and not signed in: it would fail), or None when that cannot be told (an older version, an answer not
    understood, a tool that has no way to ask): then nothing is held back. Signing in is not the only way: a key or a
    company's own service in its settings or the environment works without it, and counts as signed in."""
    env = dict(os.environ)
    if tool == 'claude':
        for name in ('settings.json', 'settings.local.json'):
            s = _json(os.path.join(home, '.claude', name))
            env.update({k: v for k, v in (s.get('env') or {}).items() if isinstance(v, str)})
            if s.get('apiKeyHelper'):
                return True, ''
    if any(env.get(k) for k in KEYS[tool]):
        return True, ''
    if tool == 'codex':
        c = _toml(os.path.join(env.get('CODEX_HOME') or os.path.join(home, '.codex'), 'config.toml')) or {}
        if c.get('model_provider') not in (None, '', 'openai'):         # a service of its own, with its own key
            return True, ''
    if tool == 'claude':
        code, out = _said([exe('claude'), 'auth', 'status'])
        try:
            d = json.loads(out[out.index('{'):out.rindex('}') + 1])
            if not isinstance(d.get('loggedIn'), bool):
                return None, ''
            return d['loggedIn'], str(d.get('email') or '') if d['loggedIn'] else ''
        except (ValueError, KeyError):
            return None, ''
    if tool == 'qwen':          # it has no command that says: what it was set up with is in its settings
        s = _json(os.path.join(home, '.qwen', 'settings.json'))
        how = ((s.get('security') or {}).get('auth') or {}).get('selectedType') if isinstance(s.get('security'), dict) else None
        return bool(how or os.path.exists(os.path.join(home, '.qwen', 'oauth_creds.json'))), ''
    if tool == 'opencode':      # it also has free models of its own, for which nobody signs in: no login is not "can't"
        code, out = _said([exe('opencode'), 'auth', 'list'])
        counts = [int(n) for n in re.findall(r'(\d+)\s+(?:credentials?|environment variables?)', out)]
        return (True if any(counts) else None), ''
    if tool == 'dsh':           # keys only: in the environment, or kept in its own credentials file
        try:
            with open(os.path.join(dsh_home(home), '.credentials.yaml'), encoding='utf-8') as f:
                return bool(re.search(r'^\s*\w+:\s*\S', f.read(), re.M)), ''
        except OSError:
            return False, ''
    if tool == 'grok':
        signed, _, _ = _grok_models()
        return signed, ''
    if tool == 'pi':
        listed = _pi_models()
        return (None if listed is None else bool(listed)), ''
    code, out = _said([exe(tool), 'login', 'status'] if tool == 'codex' else [exe(tool), 'status'])
    low = out.lower()
    if 'not logged in' in low or 'not authenticated' in low:
        return False, ''
    if 'logged in' in low:
        m = re.search(r'logged in (?:using|as|with) ([^\n]+)', out, re.I)
        return True, m.group(1).strip() if m else ''
    return None, ''


def signed_in(tool, home):
    return status(tool, home)[0]


def version(tool):
    code, out = _said([exe(tool), '--version'], timeout=8)
    m = re.search(r'\d+\.\d+[\w.\-]*', out or '') if code == 0 else None
    return m.group(0) if m else ''


LIST = {'claude': claude, 'codex': codex, 'cursor': cursor, 'qwen': qwen, 'opencode': opencode, 'dsh': dsh, 'grok': grok, 'pi': pi}


def one(tool, home):
    """Everything the page says about one assistant: see catalogue."""
    path = exe(tool)
    info = LIST[tool](home) if path else {'default': '', 'models': [], 'via': ''}
    signed, account = status(tool, home) if path else (None, '')
    if tool == 'claude' and signed and not info.get('via') and claude_due():
        threading.Thread(target=claude_look, daemon=True).start()      # what its short names stand for, behind the page
    if not any(m.get('id') == '' for m in info.get('models') or []):   # every list starts with the tool's own default
        d = info.get('default') or ''
        info = dict(info, models=[_named('', lang.N_('默认（现在是 {model}）'), model=model_name(d)) if d else _named('', lang.N_('默认'))] + list(info.get('models') or []))
    i = INFO[tool]
    return dict(info, tool=tool, label=i['label'], by=i['by'], installed=bool(path), path=path, version=version(tool) if path else '',
                signed_in=signed, account=account, ready=bool(path) and signed is not False, sign_in=SIGN_IN[tool],
                login=i['login'], then=i['then'], key=i['key'], link=i['link'], install=can_install(tool))


def can_install(tool):
    """The maker's one-line installer, when it can be run here as it is: '' when there is none, or when what it needs
    first (npm, with a folder for it that can be written without an administrator's password) is not here."""
    i = INFO[tool]
    if not i.get('install'):
        return ''
    if i.get('needs') == 'npm':
        npm = shutil.which('npm')
        if not npm:
            return ''
        code, out = _said([npm, 'prefix', '-g'], timeout=10)
        where = out.strip().splitlines()[-1] if code == 0 and out.strip() else ''
        if not where or not os.access(os.path.join(where, 'lib') if os.path.isdir(os.path.join(where, 'lib')) else where, os.W_OK):
            return ''
    return i['install']


def catalogue(home):
    """[{'tool', 'label', 'by', 'installed', 'path', 'version', 'signed_in', 'account', 'ready', 'sign_in', 'login',
    'then', 'key', 'link', 'install', 'default', 'models': [{'id', 'name'}], 'via'}], one for each assistant, all asked
    at once (each is a few commands of its own). ready: it can write a draft (installed, and not known to be signed out)."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(len(TOOLS)) as pool:
        return list(pool.map(lambda t: one(t, home), TOOLS))
