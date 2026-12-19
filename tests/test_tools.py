"""The drafting tools: whether each is signed in, how each newer one is held to the read-only tools, and what the
page can do about one that is not ready (sign in in a terminal, install it). One that is installed and not signed in is
not used to write drafts: it would only fail."""
import json
import os
import re
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from coteam3 import models, runner  # noqa: E402
from coteam3.app import App  # noqa: E402

OUT = json.dumps({'loggedIn': False, 'authMethod': 'none'})
IN = json.dumps({'loggedIn': True, 'authMethod': 'claude.ai'})


class SignedIn(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = t.name
        for p in (mock.patch.object(models, 'exe', side_effect=lambda tool: '/bin/' + tool),
                  mock.patch.dict(os.environ, {}, clear=False)):
            p.start()
            self.addCleanup(p.stop)
        for k in [k for ks in models.KEYS.values() for k in ks] + ['CODEX_HOME']:
            os.environ.pop(k, None)

    def said(self, out, code=0):
        return mock.patch.object(models, '_said', return_value=(code, out))

    def test_claude_code_says_whether_it_is_signed_in(self):
        with self.said(OUT):
            self.assertIs(models.signed_in('claude', self.home), False)
        with self.said(IN):
            self.assertIs(models.signed_in('claude', self.home), True)
        with self.said('unknown command "auth"', 1):                      # an older version: nothing is held back
            self.assertIsNone(models.signed_in('claude', self.home))

    def test_a_key_or_a_service_of_ones_own_needs_no_signing_in(self):
        os.makedirs(os.path.join(self.home, '.claude'))
        with open(os.path.join(self.home, '.claude', 'settings.json'), 'w') as f:
            json.dump({'env': {'ANTHROPIC_BASE_URL': 'http://127.0.0.1:9000'}}, f)
        with self.said(OUT):
            self.assertIs(models.signed_in('claude', self.home), True)
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'k'}), self.said('Not logged in', 1):
            self.assertIs(models.signed_in('codex', self.home), True)

    def test_codex_and_cursor(self):
        with self.said('Not logged in', 1):
            self.assertIs(models.signed_in('codex', self.home), False)
        with self.said('Logged in using ChatGPT'):
            self.assertIs(models.signed_in('codex', self.home), True)
        with self.said('✓ Logged in as a@b.c'):
            self.assertIs(models.signed_in('cursor', self.home), True)
        with self.said('Not logged in'):
            self.assertIs(models.signed_in('cursor', self.home), False)

    def test_the_catalogue_says_what_can_be_chosen_and_how_to_sign_in(self):
        with self.said(OUT), mock.patch.object(models, 'cursor', return_value={'default': '', 'models': [], 'via': ''}), \
                mock.patch.object(models, 'codex', return_value={'default': '', 'models': [], 'via': ''}):
            c = {x['tool']: x for x in models.catalogue(self.home)}
        self.assertEqual((c['claude']['installed'], c['claude']['signed_in'], c['claude']['ready']), (True, False, False))
        self.assertIn('claude auth login', c['claude']['sign_in'])
        self.assertEqual(list(c), list(models.TOOLS))


class TheApp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.app = App(os.path.join(t.name, 'state'), os.path.join(t.name, 'home'))
        self.ready = {'claude': False, 'codex': True, 'cursor': None}

        def catalogue(home):
            # True signed in, False not, '?' installed and cannot say, None not installed
            return [{'tool': k, 'label': models.LABEL[k], 'installed': v is not None, 'ready': v is not False and v is not None,
                     'signed_in': None if v == '?' else v, 'sign_in': models.SIGN_IN[k], 'default': '', 'models': []} for k, v in self.ready.items()]
        # how each tool answers when it is tried: what it says ('' it wrote nothing) and why
        self.answers, self.asked = {}, []

        def turn(tool, model, prompt, cwd, server, tools, home, resume):
            self.asked.append((tool, model, cwd))
            text, why = self.answers.get(tool, ('收到', ''))
            return {'text': text, 'error': why}
        for p in (mock.patch.object(models, 'catalogue', side_effect=catalogue),
                  mock.patch.object(models, 'exe', side_effect=lambda tool: '/bin/x' if self.ready.get(tool) is not None else ''),
                  mock.patch('coteam3.app.agent._turn', side_effect=turn)):
            p.start()
            self.addCleanup(p.stop)
        self.app.aside = lambda fn: fn()                   # behind the page, but at once here

    def test_one_not_signed_in_may_be_chosen_and_is_not_used_until_it_is(self):
        self.app.local['tool'] = 'claude'
        self.assertEqual(self.app.look_at_tools({})[1]['tool'], 'codex')          # the next one that can
        self.assertEqual(self.app.set_tool({'tool': 'claude'}), (200, {'ok': True, 'ready': False}))     # chosen all the same
        self.assertEqual(self.app.tool(), 'codex')                          # and codex writes until claude is signed in

    def test_signed_in_since_it_is_there_at_once(self):
        self.app.look_at_tools({})
        self.ready['claude'] = True                                         # its owner signed in, then opened the page
        self.assertEqual(self.app.look_at_tools({})[1]['tools'][0]['ready'], True)
        self.assertEqual(self.app.set_tool({'tool': 'claude'}), (200, {'ok': True, 'ready': True}))
        self.assertEqual(self.app.tool(), 'claude')

    def test_opening_the_page_tries_each_tool_and_one_that_writes_nothing_is_one_step_away(self):
        self.ready['cursor'] = '?'
        self.answers['cursor'] = ('', 'Error: something\n  401: {"message":"User not found."}\n')
        self.app.local['tool'] = 'cursor'
        out = self.app.look_at_tools({})[1]
        self.assertEqual(sorted(t for t, _, _ in self.asked), ['codex', 'cursor'])     # not claude: it is known to be signed out
        row = {x['tool']: x for x in out['tools']}
        self.assertEqual((row['cursor']['ready'], row['cursor']['failed']), (False, '401: {"message":"User not found."}'))
        self.assertEqual((row['codex']['ready'], row['codex']['failed']), (True, ''))
        self.assertEqual(out['tool'], 'codex')                 # the chosen one wrote nothing: the next one writes
        self.assertTrue(all('sessions/_check/' in cwd for _, _, cwd in self.asked))      # left out of what is searched

    def test_what_wrote_is_tried_again_after_a_day_and_what_did_not_whenever_the_page_is_opened(self):
        self.answers['codex'] = ('', 'no')
        self.app.look_at_tools({})
        self.app.look_at_tools({})
        self.assertEqual(len(self.asked), 1)                   # not more often than once a minute
        self.app._tried['codex']['at'] -= 61
        self.answers['codex'] = ('收到', '')
        self.app.look_at_tools({})
        self.assertEqual((len(self.asked), self.app.tool()), (2, 'codex'))
        self.app.look_at_tools({})
        self.assertEqual(len(self.asked), 2)                   # it wrote: not asked again today
        self.app.local['models']['codex'] = 'gpt-other'        # another model chosen: that one is tried
        self.app.look_at_tools({})
        self.assertEqual(self.asked[-1][:2], ('codex', 'gpt-other'))
        self.app.look_at_tools({'tool': 'codex', 'again': True})       # "try again": now, whatever was found
        self.assertEqual(len(self.asked), 4)
        again = App(self.app.dir, self.app.home)               # kept across a restart
        self.assertTrue(again._tried['codex']['ok'])

    def test_why_is_the_tools_own_words_without_a_log_lines_time_and_place(self):
        self.assertEqual(App._why('x\n2026-12-16T04:29:00.634821Z ERROR codex_models_manager::manager: failed to decode models response'),
                         'failed to decode models response')
        self.assertEqual(App._why('助手这次没有写出草稿（User not found.），请直接写回答。'), 'User not found.')
        self.assertEqual(App._why(''), '没有拿到结果')

    def test_a_draft_that_was_not_written_moves_any_tool_aside_until_it_writes_again(self):
        self.app.look_at_tools({})
        self.app._went('codex', {'text': '', 'note': '助手这次没有写出草稿（Free usage limit reached），请直接写回答。'})
        self.assertEqual((self.app.tool(), self.app._tried['codex']['why']), ('', 'Free usage limit reached'))
        self.app._went('codex', {'text': '回答', 'note': ''})
        self.assertEqual(self.app.tool(), 'codex')

    def test_signing_in_opens_the_terminal_with_the_tools_own_command(self):
        opened = []
        with mock.patch('coteam3.app.subprocess.run', side_effect=lambda args, **k: opened.append(args)):
            self.assertEqual(self.app.login_tool({'tool': 'codex'}), (200, {'ok': True}))
            self.assertEqual(self.app.login_tool({'tool': 'cursor'})[0], 409)       # not installed: nothing to sign in to
        self.assertEqual(opened[0][:3], ['/usr/bin/open', '-a', 'Terminal'])
        with open(opened[0][3], encoding='utf-8') as f:
            script = f.read()
        self.assertIn('/bin/x login', script)
        self.assertTrue(os.stat(opened[0][3]).st_mode & stat.S_IXUSR)

    def test_installing_runs_the_makers_command_behind_the_page(self):
        done = {'codex': True}
        with mock.patch.object(models, 'can_install', return_value='echo installed'), \
                mock.patch.object(models, 'exe', side_effect=lambda tool: '/bin/x' if done.get(tool) or self.ready.get(tool) else ''):
            self.ready['qwen'] = None
            self.assertEqual(self.app.install_tool({'tool': 'qwen'}), (200, {'ok': True, 'installing': True}))
            row = next(x for x in self.app._tools() if x['tool'] == 'qwen')
            self.assertFalse(row['installing'])
            self.assertIn('还是没有找到', row['install_error'])        # it ran, and the tool is still not there
        with mock.patch.object(models, 'can_install', return_value='echo boom >&2; exit 3'):
            self.app.install_tool({'tool': 'qwen'})
            self.assertEqual(self.app._installing['qwen']['error'], 'boom')
        with mock.patch.object(models, 'can_install', return_value=''):
            self.assertEqual(self.app.install_tool({'tool': 'qwen'})[0], 409)       # no one-line installer here


class ClaudeModels(unittest.TestCase):
    """Claude Code lists no models: what each short name stands for is found out by asking it one short thing."""
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        p = mock.patch.dict(models.KEPT, {'path': os.path.join(t.name, 'claude-models.json')})
        p.start()
        self.addCleanup(p.stop)
        models._claude_seen.clear()
        self.addCleanup(models._claude_seen.clear)

    def test_the_model_that_answered_is_read_from_its_answer(self):
        out = json.dumps({'is_error': False, 'modelUsage': {'claude-haiku-5-5': {'inputTokens': 30}, 'claude-opus-5-5': {'inputTokens': 900}}})
        self.assertEqual(models.claude_answered('warning\n' + out), 'claude-opus-5-5')     # a smaller one helped on the side
        self.assertEqual(models.claude_answered(json.dumps({'is_error': True, 'modelUsage': {}})), '')
        self.assertEqual(models.claude_answered('not json'), '')
        self.assertEqual(models.model_name('claude-fable-5-2'), 'Fable 5.2')

    def test_each_short_name_is_asked_once_a_day_and_the_list_says_what_it_found(self):
        answers = {'': 'claude-opus-5-5', 'opus': 'claude-opus-5-5', 'fable': '', 'sonnet': 'claude-sonnet-5-5', 'haiku': 'claude-haiku-5-5'}
        asked = []
        models.claude_look(lambda a: asked.append(a) or answers[a])
        self.assertEqual(sorted(asked), sorted(answers))
        self.assertEqual([(m['id'], m['name'], bool(m.get('off'))) for m in models.claude_models()],
                         [('', '默认（现在是 Opus 5.5）', False), ('opus', 'Opus 5.5', False), ('fable', 'Fable（你的账号用不了）', True),
                          ('sonnet', 'Sonnet 5.5', False), ('haiku', 'Haiku 5.5', False)])
        self.assertEqual(models.claude_due(), [])                       # nothing asked again soon after
        self.assertEqual(models.claude_due(time.time() + 3700), ['fable'])     # one that did not answer: again within the hour
        self.assertEqual(len(models.claude_due(time.time() + 90000)), 5)       # the others: after a day
        models._claude_seen.clear()                                       # kept across a restart
        self.assertEqual(models.claude_models()[1]['name'], 'Opus 5.5')

    def test_when_nothing_answered_none_is_said_to_be_unusable(self):
        models.claude_look(lambda a: '')
        names = [m['name'] for m in models.claude_models()]
        self.assertEqual(names[0], '默认')
        self.assertTrue(all('正在确认版本' in n for n in names[1:]))

    def test_every_list_starts_with_the_tools_own_default(self):
        with mock.patch.object(models, 'exe', return_value='/bin/x'), mock.patch.object(models, 'status', return_value=(True, '')), \
                mock.patch.object(models, 'version', return_value=''), mock.patch.dict(models.LIST, {'codex': lambda home: {
                    'default': 'gpt-6', 'models': [{'id': 'gpt-6', 'name': 'gpt-6'}], 'via': ''}}):
            got = models.one('codex', '/nowhere')
        self.assertEqual(got['models'][0], {'id': '', 'name': '默认（现在是 gpt-6）'})


class NewerTools(unittest.TestCase):
    """Qwen Code, OpenCode, Pi: whether each is signed in, and the options that hold each to the read-only tools."""
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home, self.cwd = t.name, os.path.join(t.name, 'ws')
        os.makedirs(self.cwd)
        for p in (mock.patch.object(models, 'exe', side_effect=lambda tool: '/bin/' + tool), mock.patch.dict(os.environ, {}, clear=False)):
            p.start()
            self.addCleanup(p.stop)
        for k in [k for ks in models.KEYS.values() for k in ks]:
            os.environ.pop(k, None)
        os.environ['GROK_HOME'] = os.path.join(self.home, 'grok')       # never the owner's own: Grok's trust list is written
        os.environ['DSH_HOME'] = os.path.join(self.home, 'dsh')
        self.ran = []

    def run_as(self, out):
        def fake(args, cwd, timeout, env=None, gave_up=None, stdin=None):
            self.ran.append((args, env or {}))
            return 0, out, '', 1.0
        return mock.patch.object(runner, '_run', side_effect=fake)

    def test_qwen_is_signed_in_when_it_was_set_up(self):
        self.assertIs(models.signed_in('qwen', self.home), False)
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'k'}):       # an OpenRouter key alone is not enough
            self.assertIs(models.signed_in('qwen', self.home), False)
        os.makedirs(os.path.join(self.home, '.qwen'))
        with open(os.path.join(self.home, '.qwen', 'settings.json'), 'w') as f:
            json.dump({'security': {'auth': {'selectedType': 'qwen-oauth'}}, 'model': {'name': 'qwen3-coder-plus'}}, f)
        self.assertIs(models.signed_in('qwen', self.home), True)
        self.assertEqual(models.qwen(self.home)['default'], 'qwen3-coder-plus')

    def test_opencode_with_no_login_may_still_use_its_free_models(self):
        with mock.patch.object(models, '_said', return_value=(0, 'Credentials ~/.local/share/opencode/auth.json\n0 credentials\n')):
            self.assertIsNone(models.signed_in('opencode', self.home))
        with mock.patch.object(models, '_said', return_value=(0, '1 credentials\n')):
            self.assertIs(models.signed_in('opencode', self.home), True)

    def test_pi_is_signed_in_when_it_lists_a_model(self):
        head = 'provider    model    context\n'
        with mock.patch.object(models, '_said', return_value=(0, head + 'openrouter  ~anthropic/claude-sonnet-latest  1M\n')):
            self.assertIs(models.signed_in('pi', self.home), True)
        with mock.patch.object(models, '_said', return_value=(0, head)):
            self.assertIs(models.signed_in('pi', self.home), False)

    def test_qwen_gets_our_server_only_and_none_of_its_own_tools(self):
        out = json.dumps([{'type': 'result', 'result': '回答', 'is_error': False, 'session_id': 's1'}])
        with self.run_as(out):
            r = runner.qwen('', 'q', self.cwd, ['py', 'srv'], ['search_local_docs'])
            runner.qwen('', 'q', self.cwd, ['py', 'srv'], ['search_local_docs'], resume='s1')
        (new, env), (again, _) = self.ran
        self.assertEqual((r['text'], r['session']), ('回答', 's1'))
        self.assertEqual(new[new.index('--allowed-mcp-server-names') + 1], 'agent_team')
        self.assertEqual(new[new.index('--allowed-tools') + 1], 'mcp__agent_team__search_local_docs')
        self.assertTrue({'run_shell_command', 'read_file', 'web_fetch', 'write_file', 'edit'} <= set(new[new.index('--exclude-tools') + 1].split(',')))
        self.assertEqual(list(json.loads(new[new.index('--mcp-config') + 1])['mcpServers']), ['agent_team'])
        self.assertIn('--session-id', new)
        self.assertEqual(again[again.index('--resume') + 1], 's1')
        self.assertEqual(env['QWEN_CODE_UNATTENDED_RETRY'], '0')

    def test_opencode_denies_everything_but_our_server(self):
        out = '\n'.join(json.dumps(e) for e in [{'type': 'text', 'sessionID': 'ses_1', 'part': {'text': '我查一下'}},
                                                {'type': 'tool_use', 'sessionID': 'ses_1', 'part': {'tool': 'agent_team_search_local_docs'}},
                                                {'type': 'text', 'sessionID': 'ses_1', 'part': {'text': '回答'}}])
        with self.run_as(out):
            r = runner.opencode('', 'q', self.cwd, ['py', 'srv'], resume='ses_1')
        args, env = self.ran[0]
        self.assertEqual((r['text'], r['session']), ('回答', 'ses_1'))          # what it said before looking is not the answer
        cfg = json.loads(env['OPENCODE_CONFIG_CONTENT'])
        self.assertEqual(list(cfg['mcp']), ['agent_team'])
        self.assertEqual((cfg['permission']['*'], cfg['permission']['bash'], cfg['permission']['agent_team_*']), ('deny', 'deny', 'allow'))
        self.assertIn('--pure', args)
        self.assertEqual(args[args.index('--session') + 1], 'ses_1')

    def test_opencode_is_ended_when_it_gives_up(self):
        """After its service refuses it may keep running: it is ended at the error, not waited for."""
        line = json.dumps({'type': 'error', 'error': {'name': 'APIError', 'data': {'message': 'Free usage limit reached'}}})
        t0 = time.time()
        code, out, why, secs = runner._run([sys.executable, '-c', 'import time,sys; print(%r, flush=True); time.sleep(30)' % line],
                                           self.cwd, 60, gave_up=runner._opencode_gave_up)
        self.assertLess(time.time() - t0, 10)
        self.assertEqual((code, why), (-1, 'Free usage limit reached'))

    def test_pi_offers_only_our_tools_and_does_not_start_over_quietly(self):
        end = {'type': 'agent_end', 'messages': [{'role': 'assistant', 'content': [{'type': 'text', 'text': '回答'}], 'stopReason': 'stop'}]}
        with self.run_as(json.dumps(end)):
            r = runner.pi('', 'q', self.cwd, ['py', 'srv'])
            gone = runner.pi('', 'q', self.cwd, ['py', 'srv'], resume='not-there')
        args, _ = self.ran[0]
        self.assertEqual(r['text'], '回答')
        self.assertEqual(args[args.index('--tools') + 1], 'mcp__agent_team__*')
        with open(os.path.join(self.cwd, '.pi', 'mcp.json')) as f:
            self.assertEqual(list(json.load(f)['mcpServers']), ['agent_team'])
        self.assertEqual(len(self.ran), 1)                  # a session that is not there: not run, said as an error
        self.assertTrue(gone['error'] and not gone['text'])

    def test_dsh_is_signed_in_with_a_key_kept_or_in_the_environment(self):
        self.assertIs(models.signed_in('dsh', self.home), False)
        os.makedirs(os.environ['DSH_HOME'])
        with open(os.path.join(os.environ['DSH_HOME'], '.credentials.yaml'), 'w') as f:
            f.write('DEEPSEEK_API_KEY: sk-1\n')
        self.assertIs(models.signed_in('dsh', self.home), True)
        with open(os.path.join(os.environ['DSH_HOME'], 'settings.yaml'), 'w') as f:
            f.write('agent-default-model:\n  provider: deepseek-official\n  model: deepseek-v4-pro\n')
        self.assertEqual(models.dsh(self.home)['default'], 'deepseek-official/deepseek-v4-pro')

    def test_grok_says_whether_it_is_signed_in_when_it_lists_its_models(self):
        models._kept.pop('grok', None)
        with mock.patch.object(models, '_said', return_value=(1, 'You are not authenticated.\n\nDefault model: grok-4.6\n')):
            self.assertIs(models.signed_in('grok', self.home), False)
        with mock.patch.object(models, '_said', return_value=(0, 'Available models:\n  * grok-4.6 (default)\n  - grok-4.5\n')):
            self.assertIs(models.signed_in('grok', self.home), True)
            self.assertEqual(models._grok_models(), (True, 'grok-4.6', ['grok-4.6', 'grok-4.5']))

    def test_dsh_switches_off_every_plugin_that_gives_the_model_a_tool(self):
        composed = """- id: llm
  name: '@deepseek-ai/dsh-llm'
- id: tool-bash
  name: '@deepseek-ai/dsh-tool-bash'
- id: tool-executor-native
  name: '@deepseek-ai/dsh-tool-executor-native'
- id: web-fetch-http
  name: '@deepseek-ai/dsh-web-fetch-http'
- id: session-log-deepseek
  name: '@deepseek-ai/dsh-session-log-deepseek'
- id: my-own-server
  name: '@deepseek-ai/dsh-mcp-client'
- id: bash-sandbox
  name: '@deepseek-ai/dsh-bash-sandbox'
"""
        patch = runner.dsh_patch(composed, self.cwd, ['py', 'srv'])
        off = set(re.findall(r'- id: (\S+)\n  disabled: true', patch))
        self.assertEqual(off, {'tool-bash', 'web-fetch-http', 'session-log-deepseek', 'my-own-server'})    # the sandbox stays: the permission presets need it
        self.assertIn('serverName: agent_team', patch)

    def test_dsh_gets_the_question_on_stdin_and_goes_on_in_its_session(self):
        seen = []

        def fake(args, cwd, timeout, env=None, gave_up=None, stdin=None):
            seen.append((args, stdin))
            if '--dump-config' in args:
                return 0, "- id: tool-bash\n  name: '@deepseek-ai/dsh-tool-bash'\n", '', 0.1
            return 0, json.dumps({'type': 'final', 'sessionId': 'session-1', 'reason': {'kind': 'completed'}, 'text': '回答'}), '', 1.0
        with mock.patch.object(runner, '_run', side_effect=fake):
            r = runner.dsh('', '问题', self.cwd, ['py', 'srv'], resume='session-1')
        args, stdin = seen[1]
        self.assertEqual((r['text'], r['session'], stdin), ('回答', 'session-1', '问题'))
        self.assertEqual(args[args.index('--permission-mode') + 1], 'read-only')
        self.assertEqual(args[args.index('--session-id') + 1], 'session-1')

    def test_grok_trusts_its_folder_switches_off_every_other_server_and_allows_only_ours(self):
        seen = []

        def fake(args, cwd, timeout, env=None, gave_up=None, stdin=None):
            seen.append(args)
            if 'inspect' in args:
                return 0, json.dumps({'mcpServers': [{'name': 'agent_team'}, {'name': 'google-workspace'}, {'name': 'notion'}]}), '', 0.1
            return 0, json.dumps({'text': '回答', 'stopReason': 'end_turn', 'sessionId': 's1'}), '', 1.0
        with mock.patch.object(runner, '_run', side_effect=fake):
            r = runner.grok('', '问题', self.cwd, ['py', 'srv'])
            runner.grok('', '问题', self.cwd, ['py', 'srv'], resume='s1')
        self.assertEqual((r['text'], r['session']), ('回答', 's1'))
        with open(os.path.join(os.environ['GROK_HOME'], 'trusted_folders.toml')) as f:
            trust = f.read()
        self.assertEqual(trust.count('[folders.%s]' % json.dumps(self.cwd)), 1)        # once, however many runs
        with open(os.path.join(self.cwd, '.grok', 'config.toml')) as f:
            cfg = f.read()
        self.assertIn('[mcp_servers."google-workspace"]\ncommand = "/usr/bin/false"\nenabled = false', cfg)
        self.assertNotIn('[mcp_servers."agent_team"]', cfg)
        args = seen[1]
        self.assertEqual(args[args.index('--allow') + 1], 'MCPTool(agent_team__*)')
        self.assertEqual(args[args.index('--permission-mode') + 1], 'dontAsk')
        self.assertIn('--disable-web-search', args)
        self.assertEqual(seen[3][seen[3].index('--resume') + 1], 's1')

    def test_grok_stopped_for_a_tool_it_may_not_use_is_said_so(self):
        out = json.dumps({'text': '', 'stopReason': 'cancelled', 'sessionId': 's1'})
        with mock.patch.object(runner, '_run', side_effect=lambda args, *a, **k: (0, json.dumps({'mcpServers': []}) if 'inspect' in args else out, '', 1.0)):
            r = runner.grok('', '问题', self.cwd, ['py', 'srv'])
        self.assertEqual((r['text'], r['session']), ('', ''))
        self.assertIn('不允许的工具', r['error'])

    def test_an_installer_that_needs_npm_is_not_offered_without_it(self):
        with mock.patch.object(models.shutil, 'which', return_value=None):
            self.assertEqual(models.can_install('codex'), '')
        self.assertTrue(models.can_install('opencode').startswith('curl -fsSL https://opencode.ai/'))


if __name__ == '__main__':
    unittest.main()
