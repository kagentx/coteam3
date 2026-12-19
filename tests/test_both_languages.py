"""Each way a person goes, once in Chinese and once in English: what the page, the Mac app and a browser are told is in
the language its owner reads the app in. In English no Chinese is left in anything shown (the people, their questions
and their answers are written in English here, so any Chinese found is the app's own); in Chinese what is refused is
said in Chinese. Both languages go the same way: each step is answered with the same status in both."""
import os
import re
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flow import ALEX, MIA, SAM, Fixture  # noqa: E402
import test_web  # noqa: E402
from coteam3 import lang, notify, runner  # noqa: E402

HAN = re.compile(r'[㐀-鿿！-～、-】]')
SHOWN_AS_IS = {'中文'}          # each language's own name, as its readers write it (lang.NAMES)
KEYS = {'named'}               # a source as tools.SOURCES names it: told to teammates, whose page says it in theirs
ALEX_KEY, MIA_KEY = 'alex-chen-example-com', 'mia-lin-example-com'

TEXT = {
    'zh': {'q': '下周的发布还按周四上线吗？', 'a': '还是周四。', 'no': '这个要问 Sam', 'self': '我这周主要在做什么？',
           'reply': '===回复===\n草稿：回答了 %d 个问题\n===拿不准===\n- 只有一处依据\n===用到的资料===\n- 无'},
    'en': {'q': 'Are we still shipping on Thursday?', 'a': 'Still Thursday.', 'no': 'Ask Sam about this one', 'self': 'What am I on this week?',
           'reply': '===Reply===\nDraft: answered %d questions\n===Not sure===\n- Only one source\n===Sources used===\n- none'},
}
WINDOW = {'zh': 'zh-CN,zh;q=0.9,en;q=0.8', 'en': 'en-US,en;q=0.9'}


def strings(x, where=''):
    """Every piece of text in an answer, with where it is in it."""
    if isinstance(x, str):
        yield where, x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield from strings(v, '%s.%s' % (where, k))
    elif isinstance(x, (list, tuple)):
        for i, v in enumerate(x):
            yield from strings(v, '%s[%d]' % (where, i))


class Said:
    """Mixin: keeps what each step was answered, and checks it for the language of the test."""
    CODE = ''

    def said_setup(self):
        self.heard = []                 # (step, status, answer)
        text = TEXT[self.CODE]

        def run(model, prompt, cwd, server, tools, resume=''):
            n = len([line for line in prompt.split('\n') if line[:1] in '「“' and line[-1:] in '」”'])
            return {'text': text['reply'] % max(n, 1), 'denied': [], 'cost': None, 'seconds': 1.0, 'error': '',
                    'session': resume or 'session-%d' % len(self.heard)}
        p = mock.patch.object(runner, 'claude', side_effect=run)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lang.within, None)

    def t(self, key):
        return TEXT[self.CODE][key]

    def keep(self, step, status, out):
        self.heard.append((step, status, out))
        return status, out

    def leaks(self):
        """In English: every piece of Chinese in what was answered, as 'step: where: text'."""
        return ['%s: %s: %s' % (step, where, s[:80]) for step, _, out in self.heard for where, s in strings(out)
                if HAN.search(s) and s not in SHOWN_AS_IS and where.rsplit('.', 1)[-1] not in KEYS]

    def check(self, statuses):
        self.assertEqual([(step, status) for step, status, _ in self.heard], statuses)
        if self.CODE == 'en':
            self.assertEqual(self.leaks(), [])
        else:
            refused = [(step, out['error']) for step, status, out in self.heard
                       if isinstance(out, dict) and status >= 400 and isinstance(out.get('error'), str)]
            self.assertTrue(refused, 'no step was refused: nothing to check the Chinese of')
            self.assertEqual([r for r in refused if not HAN.search(r[1])], [])


class OnTheMac(Said):
    """On a computer of their own: the page of the Mac app (App.handle)."""

    def setUp(self):
        super().setUp()
        self.said_setup()

    def say(self, app, method, path, body=None, query=None, step=''):
        r = app.handle(method, path, query or {}, body, WINDOW[self.CODE])
        self.assertIsNotNone(r, path)
        return self.keep(step or '%s %s' % (method, path), *r)

    def look(self, app, step):
        for what, q in (('state', {}), ('badge', {'after': '0'})):
            self.say(app, 'GET', what, query=q, step='%s: %s' % (step, what))

    def chose(self, app):
        self.assertEqual(self.say(app, 'POST', 'lang', {'lang': self.CODE})[0], 200)

    def test_logging_in_and_making_a_team(self):
        alex = self.computer(ALEX)
        self.look(alex, 'not logged in')
        self.say(alex, 'POST', 'login-start', {'email': 'not an address', 'relay': self.url})
        self.say(alex, 'POST', 'login-start', {'email': ALEX, 'relay': self.url})
        self.say(alex, 'POST', 'login-finish', {'code': '000000'})
        self.say(alex, 'POST', 'login-finish', {'code': self.code(ALEX)})
        self.look(alex, 'in no team')
        self.say(alex, 'POST', 'ask', {'to': MIA_KEY, 'text': self.t('q')}, step='ask before a team')
        self.say(alex, 'POST', 'create-team', {'name': 'Release crew'})
        self.look(alex, 'in the team')
        self.check([('not logged in: state', 200), ('not logged in: badge', 200),
                    ('POST login-start', 400), ('POST login-start', 200), ('POST login-finish', 400), ('POST login-finish', 200),
                    ('in no team: state', 200), ('in no team: badge', 200), ('ask before a team', 409),
                    ('POST create-team', 200), ('in the team: state', 200), ('in the team: badge', 200)])

    def test_asking_drafting_answering_declining_and_deleting(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.chose(alex)
        self.chose(mia)
        self.all(alex, mia, alex)
        cid = self.say(alex, 'POST', 'ask', {'to': MIA_KEY, 'text': self.t('q')})[1]['id']
        self.say(alex, 'POST', 'ask', {'to': MIA_KEY, 'text': ''}, step='an empty question')
        self.say(alex, 'POST', 'ask', {'to': 'nobody-example-com', 'text': self.t('q')}, step='to nobody in the team')
        mia.tick(time.time())
        self.look(mia, 'a draft waits')
        self.say(mia, 'GET', 'conv', query={'id': cid})
        self.say(mia, 'GET', 'thread', query={'with': ALEX_KEY})
        self.say(mia, 'POST', 'confirm', {'id': cid, 'kind': 'answered', 'text': self.t('a')})
        alex.tick(time.time())
        self.look(alex, 'answered')
        self.say(alex, 'GET', 'conv', query={'id': cid}, step='the answer')
        cid2 = self.say(alex, 'POST', 'ask', {'to': MIA_KEY, 'text': self.t('q')}, step='asked again')[1]['id']
        mia.tick(time.time())
        self.say(mia, 'POST', 'confirm', {'id': cid2, 'kind': 'declined', 'text': self.t('no')}, step='declined')
        alex.tick(time.time())
        self.look(alex, 'declined')
        ids = [m['id'] for m in alex.conv_view(cid2)[1]['messages']]
        self.say(alex, 'POST', 'delete', {'ids': ids})
        self.say(alex, 'GET', 'log')
        self.check([('POST lang', 200), ('POST lang', 200), ('POST ask', 200), ('an empty question', 400), ('to nobody in the team', 409),
                    ('a draft waits: state', 200), ('a draft waits: badge', 200), ('GET conv', 200), ('GET thread', 200),
                    ('POST confirm', 200), ('answered: state', 200), ('answered: badge', 200), ('the answer', 200),
                    ('asked again', 200), ('declined', 200), ('declined: state', 200), ('declined: badge', 200),
                    ('POST delete', 200), ('GET log', 200)])

    def test_no_drafting_tool_and_the_first_steps(self):
        alex = self.person(ALEX)
        self.chose(alex)
        cid = self.say(alex, 'POST', 'ask', {'to': ALEX_KEY, 'text': self.t('self')}, step='a question to oneself')[1]['id']
        with mock.patch('coteam3.models.exe', return_value=''):
            alex.tick(time.time())
        self.look(alex, 'no tool wrote a draft')
        self.say(alex, 'GET', 'conv', query={'id': cid})
        self.say(alex, 'POST', 'tool', {'tool': 'no-such-tool'})
        self.check([('POST lang', 200), ('a question to oneself', 200), ('no tool wrote a draft: state', 200),
                    ('no tool wrote a draft: badge', 200), ('GET conv', 200), ('POST tool', 400)])

    def test_inviting_until_the_team_is_full(self):
        alex = self.person(ALEX)
        self.chose(alex)
        self.say(alex, 'POST', 'invite', {'emails': [MIA]})
        self.say(alex, 'POST', 'invite', {'emails': ['not an address']}, step='not an address')
        self.say(alex, 'POST', 'invite', {'emails': [SAM, 'kim.lee@example.com']}, step='one place, two people')
        self.say(alex, 'POST', 'invite', {'emails': [SAM]})
        self.say(alex, 'POST', 'invite', {'emails': ['kim.lee@example.com']}, step='no place left')
        self.say(alex, 'POST', 'name', {'name': ''}, step='no name')
        self.look(alex, 'a full team')
        self.check([('POST lang', 200), ('POST invite', 200), ('not an address', 409), ('one place, two people', 409),
                    ('POST invite', 200), ('no place left', 409), ('no name', 400), ('a full team: state', 200), ('a full team: badge', 200)])

    def test_settings_and_what_they_refuse(self):
        alex = self.person(ALEX)
        self.chose(alex)
        self.say(alex, 'POST', 'unsaid', {'text': 'x' * 5000}, step='what is not said, too long')
        self.say(alex, 'POST', 'local-dirs', {'dirs': ['/no/such/folder']}, step='a folder that is not there')
        self.say(alex, 'POST', 'site-add', {'url': 'not a site'}, step='a site that is no address')
        self.say(alex, 'POST', 'lang', {'lang': 'fr'}, step='a language there is not')
        with mock.patch.dict(os.environ, {'COTEAM3_SHELL_LOG': os.path.join(self.tmp.name, 'shell.log')}):   # not this computer's own
            self.say(alex, 'GET', 'diagnostics')
        self.look(alex, 'settings')
        statuses = [(step, status) for step, status, _ in self.heard]
        self.assertEqual(statuses[0], ('POST lang', 200))
        for step, status in statuses[1:5]:
            self.assertGreaterEqual(status, 400, step)
        self.check(statuses)


class OnTheMacInChinese(OnTheMac, Fixture):
    CODE = 'zh'


class OnTheMacInEnglish(OnTheMac, Fixture):
    CODE = 'en'


class Notices(unittest.TestCase):
    """What a notification on the Mac says, for each thing that is told."""
    EVENTS = [{'kind': 'draft', 'who': 'Mia Lin', 'unsure': 0}, {'kind': 'draft', 'who': 'Mia Lin', 'unsure': 2},
              {'kind': 'draft', 'who': 'Mia Lin', 'manual': True}, {'kind': 'draft'},
              {'kind': 'answer', 'who': 'Mia Lin', 'answer': 'declined'}, {'kind': 'answer', 'who': 'Mia Lin', 'answer': 'talk'},
              {'kind': 'answer', 'who': 'Mia Lin', 'answer': 'auto'}, {'kind': 'answer', 'who': 'Mia Lin', 'answer': 'answered'}]

    def told(self, code):
        lang.within(type('In', (), {'lang': lambda self: code})())
        self.addCleanup(lang.within, None)
        return [notify.words(e) for e in self.EVENTS]

    def test_in_english_nothing_of_it_is_in_chinese(self):
        told = self.told('en')
        self.assertTrue(all(told), told)
        self.assertEqual(['%s / %s' % w for w in told if HAN.search(w[0] + w[1])], [])

    def test_in_chinese_each_says_the_same_things(self):
        zh, en = self.told('zh'), self.told('en')
        self.assertEqual([w is None for w in zh], [w is None for w in en])
        self.assertTrue(all(HAN.search(w[0] + w[1]) for w in zh), zh)


class InABrowser(Said):
    """In a browser at the relay (relay/web.py), its window in this language, with no Mac app."""

    def setUp(self):
        super().setUp()
        self.said_setup()

    def browser(self, **kw):
        b = super().browser(**kw)
        ask, code = b.ask, self.CODE

        def asked(method, path, body=None, **kw):             # every browser here reads its window's language
            import http.client
            orig = http.client.HTTPConnection.request

            def request(conn, m, p, data=None, headers=None, **more):
                return orig(conn, m, p, data, dict(headers or {}, **{'Accept-Language': WINDOW[code]}), **more)
            with mock.patch.object(http.client.HTTPConnection, 'request', request):
                return ask(method, path, body, **kw)
        b.ask = asked
        return b

    def test_asking_and_answering_without_a_mac(self):
        mia_mac = self.person(MIA)
        iris = self.browser()
        self.keep('GET /', iris.ask('GET', '/')[0], {})          # the page itself carries both languages (test_lang)
        self.keep('not logged in: state', *iris.get('state'))
        self.keep('login-start, no address', *iris.post('login-start', {'email': 'nope'}))
        self.assertEqual(mia_mac.invite({'emails': [ALEX]})[0], 200)
        self.web_login(iris, ALEX)
        self.keep('lang', *iris.post('lang', {'lang': self.CODE}))
        self.keep('state', *iris.get('state'))
        out = self.keep('ask', *iris.post('ask', {'to': MIA_KEY, 'text': self.t('q')}))[1]
        self.keep('only on a mac', *iris.post('local-dirs', {'dirs': ['/tmp']}))
        self.keep('agent code', *iris.post('agent-code', {}))
        mia_mac.tick(time.time())
        self.assertEqual(mia_mac.confirm({'id': out['id'], 'kind': 'answered', 'text': self.t('a')})[0], 200)
        core = self.core(ALEX)
        core.tick(time.time())
        self.keep('the answer', *iris.ask('GET', '/api/conv?id=' + out['id'])[:2])
        cid = mia_mac.ask({'to': ALEX_KEY, 'text': self.t('q')})[1]['id']
        core.tick(time.time())
        self.keep('asked, no mac to draft', *iris.ask('GET', '/api/conv?id=' + cid)[:2])
        mia = self.browser()                                    # her Mac is there, and off
        self.web_login(mia, MIA)
        self.keep('lang, with a mac', *mia.post('lang', {'lang': self.CODE}))
        with mock.patch.object(type(self.core(MIA)), 'mac_on', return_value=False):
            self.keep('her mac is off', *mia.post('local-dirs', {'dirs': ['/tmp']}))
            self.keep('her mac is off, rewrite', *mia.post('revise', {'id': cid}))
        self.check([('GET /', 200), ('not logged in: state', 200), ('login-start, no address', 400), ('lang', 200),
                    ('state', 200), ('ask', 200), ('only on a mac', 404), ('agent code', 200), ('the answer', 200),
                    ('asked, no mac to draft', 200), ('lang, with a mac', 200), ('her mac is off', 409), ('her mac is off, rewrite', 409)])


class InABrowserInChinese(InABrowser, test_web.Case):
    CODE = 'zh'


class InABrowserInEnglish(InABrowser, test_web.Case):
    CODE = 'en'


if __name__ == '__main__':
    unittest.main()
