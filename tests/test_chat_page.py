"""What the conversation page says before and after a question: how long a colleague took to
answer me (only what happened, the last 30 days), how many questions their agent has on hand, a question that goes on
from one of the answers ("ask on from this one"), and a link of a message opened in the browser."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_flow import ALEX, MIA, SAM, Fixture  # noqa: E402
from coteam3 import app as app_module, talk  # noqa: E402

DAY = 86400


def conv(questions, answers, reopens=()):
    return {'questions': [dict(q) for q in questions], 'answers': [dict(a) for a in answers], 'reopens': list(reopens), 'to': 'mia'}


class Pace(unittest.TestCase):
    def test_each_answer_from_when_it_was_asked_oldest_first(self):
        now = 100 * DAY
        c = conv([{'id': 'q1', 'at': now - 3600}, {'id': 'q2', 'at': now - 1000}],
                 [{'id': 'a2', 'at': now - 40, 'covers': ['q2']}, {'id': 'a1', 'at': now - 3000, 'covers': ['q1']}])
        self.assertEqual(talk.pace(c, now), [600, 960])

    def test_not_answering_or_moving_to_a_talk_is_not_an_answer_and_old_or_deleted_ones_do_not_count(self):
        now = 100 * DAY
        c = conv([{'id': 'q%d' % i, 'at': now - 40 * DAY} for i in range(5)],
                 [{'id': 'a0', 'at': now - 31 * DAY, 'covers': ['q0']},                  # older than 30 days
                  {'id': 'a1', 'at': now - 2 * DAY, 'covers': ['q1'], 'kind': 'declined'},
                  {'id': 'a2', 'at': now - 2 * DAY, 'covers': ['q2'], 'kind': 'talk'},
                  {'id': 'a3', 'at': now - DAY, 'covers': ['q3'], 'deleted': True},
                  {'id': 'a4', 'at': now - DAY, 'covers': ['q4'], 'auto': True}])         # sent by the agent: an answer
        self.assertEqual(talk.pace(c, now), [39 * DAY])

    def test_answered_again_counts_from_when_its_owner_asked_for_it(self):
        now = 100 * DAY
        c = conv([{'id': 'q1', 'at': now - 5 * DAY}],
                 [{'id': 'a1', 'at': now - 5 * DAY + 60, 'covers': ['q1']}, {'id': 'a2', 'at': now - 100, 'covers': ['q1']}],
                 [{'by': 'mia', 'at': now - 400, 'covers': ['q1']}])
        self.assertEqual(talk.pace(c, now), [60, 300])


class Quote(unittest.TestCase):
    def test_the_answer_it_goes_on_from_is_said_before_the_question(self):
        self.assertEqual(app_module.with_quote({'text': '那压测呢？'}), '那压测呢？')
        said = app_module.with_quote({'text': '那压测呢？', 'quote': '周四上线，\n\n**灰度**两天'})
        self.assertEqual(said, '（接着你之前的这条回答问：「周四上线， **灰度**两天」）\n那压测呢？')
        self.assertIn('…」', app_module.with_quote({'text': 'x', 'quote': '长' * 400}))


class Page(Fixture):
    def two(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        return alex, mia

    def answer(self, alex, mia, text):
        z = mia.thread_view(ALEX)[1]['zones'][0]
        self.assertEqual(mia.confirm({'id': z['conv'], 'q': z['q'], 'kind': 'answered', 'text': text})[0], 200)
        alex.tick(time.time())

    def test_a_question_goes_on_from_an_answer_and_her_agent_is_told_which(self):
        alex, mia = self.two()
        alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})
        mia.tick(time.time())
        self.answer(alex, mia, '还是周四，先灰度两天。')
        answer = [m for m in alex.thread_view(MIA)[1]['messages'] if m['kind'] == 'a'][-1]
        self.assertEqual(alex.ask({'to': MIA, 'text': '灰度谁来盯？', 'quote': answer['text']})[0], 200)
        mia.tick(time.time())
        self.assertIn('（接着你之前的这条回答问：「还是周四，先灰度两天。」）\n灰度谁来盯？', self.prompts[-1])
        for who, other in ((alex, MIA), (mia, ALEX)):           # both see what it went on from
            q = [m for m in who.thread_view(other)[1]['messages'] if m['kind'] == 'q'][-1]
            self.assertEqual((q['text'], q['quote']), ('灰度谁来盯？', '还是周四，先灰度两天。'))
        first = [m for m in alex.thread_view(MIA)[1]['messages'] if m['kind'] == 'q'][0]
        self.assertEqual(first['quote'], '')

    def test_what_is_ahead_of_my_question_is_others_questions_not_mine(self):
        alex, mia = self.two()
        mia._work = lambda now, only=None: None             # busy elsewhere: nothing is drafted yet
        alex.ask({'to': MIA, 'text': '一'})
        alex.box.sync()
        mia.tick(time.time())
        alex.tick(time.time())
        view = alex.thread_view(MIA)[1]
        self.assertEqual((view['load'], view['ahead'], view['mine_open']), (1, 0, 1))      # the one on hand is mine
        self.assertEqual(self.admin, alex)
        self.assertEqual(alex.invite({'emails': [SAM]})[0], 200)
        sam = self.person(SAM)
        self.all(sam, mia, alex)
        sam.ask({'to': MIA, 'text': '三'})               # someone else's question reaches her agent too
        sam.box.sync()
        mia.tick(time.time())
        mia._said_load()                                  # what her agent's pass does: her card says how many
        alex.tick(time.time())
        view = alex.thread_view(MIA)[1]
        self.assertEqual((view['load'], view['ahead'], view['mine_open']), (2, 1, 1))
        with mock.patch('coteam3.app.HERE', -1):
            self.assertIsNone(alex.thread_view(MIA)[1]['ahead'])

    def test_how_long_she_took_and_how_many_questions_her_agent_has(self):
        alex, mia = self.two()
        view = alex.thread_view(MIA)[1]
        self.assertEqual((view['pace'], view['load']), ([], 0))
        real = mia._work
        mia._work = lambda now, only=None: None             # busy elsewhere: nothing is drafted yet
        alex.ask({'to': MIA, 'text': '一'})
        alex.ask({'to': MIA, 'text': '二'})
        self.assertEqual(alex.thread_view(MIA)[1]['load'], 2)
        with mock.patch('coteam3.app.HERE', -1):             # not here: nothing is said of how many
            self.assertIsNone(alex.thread_view(MIA)[1]['load'])
        mia._work = real
        mia.tick(time.time())
        self.answer(alex, mia, '回答一')
        view = alex.thread_view(MIA)[1]
        self.assertEqual(len(view['pace']), 1)
        self.assertTrue(0 <= view['pace'][0] < 600)
        self.assertEqual(mia.thread_view(ALEX)[1]['pace'], [])          # she asked Alex nothing
        self.assertEqual(alex.thread_view(ALEX)[1]['pace'], [])         # asking oneself is not counted

    def test_a_link_opens_in_the_browser_and_nothing_else_does(self):
        alex = self.person(ALEX)
        with mock.patch('coteam3.app.subprocess.run') as run:
            self.assertEqual(alex.open_link({'url': 'https://example.com/docs/zh/quickstart?a=1&b=2'}), (200, {'ok': True}))
            run.assert_called_once_with(['/usr/bin/open', 'https://example.com/docs/zh/quickstart?a=1&b=2'], timeout=10, check=True, capture_output=True)
            for bad in ('javascript:alert(1)', 'file:///etc/passwd', '-a Calculator', 'https://a.example.com/x y', 'https:///x', '', 'https://' + 'a' * 2000):
                self.assertEqual(alex.open_link({'url': bad})[0], 400, bad)
            self.assertEqual(run.call_count, 1)
            run.side_effect = subprocess.CalledProcessError(1, 'open')
            status, out = alex.open_link({'url': 'http://example.com'})
            self.assertEqual((status, out['ok']), (200, False))



PAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'coteam3', 'static', 'index.html')
# The page's own esc() and inline(), run by node on each line; prints what each became.
RUN_INLINE = r"""
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const esc = eval(src.match(/const esc = (s => [^\n]+);/)[1]);
const inline = eval('(' + src.match(/function inline\(t\)\{[\s\S]*?\n\}/)[0] + ')');
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(t => inline(esc(t)))));
"""


@unittest.skipUnless(shutil.which('node'), 'node is not on this computer')
class Links(unittest.TestCase):
    """What a colleague writes is shown with a little Markdown: no text of theirs becomes a tag of its own."""

    def made(self, *texts):
        out = subprocess.run(['node', '-e', RUN_INLINE, PAGE, json.dumps(texts)], capture_output=True, text=True, timeout=30, check=True)
        return json.loads(out.stdout)

    def test_a_link_inside_a_links_address_does_not_break_out_of_it(self):
        made = self.made('[看这里](https://a.com/,https://b/onmouseover=alert(1))', 'https://e.com/"onclick=x')
        for html in made:
            tags = [t for t in re.findall(r'<[^>]*>', html) if t not in ('<code>', '</code>', '<b>', '</b>', '</a>')]
            self.assertTrue(all(re.fullmatch(r'<a data-href="[^"<>]*">', t) for t in tags), html)
        self.assertEqual(made[0], '<a data-href="https://a.com/,https://b/onmouseover=alert(1">看这里</a>)')

    def test_links_bold_and_code_are_made_as_before(self):
        self.assertEqual(self.made('[a](https://a.com/) and https://b.com/c.', '`https://c.com` and **bold https://d.com**'),
                         ['<a data-href="https://a.com/">a</a> and <a data-href="https://b.com/c">https://b.com/c</a>.',
                          '<code>https://c.com</code> and <b>bold <a data-href="https://d.com">https://d.com</a></b>'])


if __name__ == '__main__':
    unittest.main()
