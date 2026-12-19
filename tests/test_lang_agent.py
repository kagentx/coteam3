"""What the agent is told, and what it writes back, in the two languages: the task in
its owner's language, the reply in the language the question was asked in, and the three parts read whichever marks
they have. Teammates are told the kinds of sources as tools.SOURCES has them; each one's page says them in theirs."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from coteam3 import agent, connections, lang, models, tools  # noqa: E402


class In:
    """A core whose owner reads the app in this language (lang.within takes any such)."""
    def __init__(self, code):
        self.code = code

    def lang(self):
        return self.code


class Language(unittest.TestCase):
    def tearDown(self):
        lang.within(None)

    def in_(self, code):
        lang.within(In(code))

    NOW = time.mktime((2026, 12, 16, 15, 0, 0, 0, 0, -1))

    def test_both_tasks_say_the_reply_is_in_the_language_of_the_question(self):
        en = agent.task([('Iris Wu', 'When do we ship?')], [], ['Notion'], self.NOW, code='en')
        zh = agent.task([('林夏', '哪天上线')], [], ['Notion'], self.NOW, code='zh')
        self.assertIn('Write the reply in the language the question was asked in', en)
        self.assertIn('回复用他提问用的语言写', zh)
        for piece in ('My teammate Iris Wu asked me a question in Co Team 3', '“When do we ship?”', 'Today is 2026-12-16 (Wednesday)',
                      'What can be looked in now: Notion.', '===Reply===', '===Not sure===', '===Sources used==='):
            self.assertIn(piece, en)
        self.assertNotRegex(en.split('“When do we ship?”')[1], r'[一-鿿]')      # nothing else of it in Chinese

    def test_the_task_is_in_its_owners_language_of_now(self):
        self.in_('en')
        self.assertIn('===Reply===', agent.task([('Iris', 'q')], [], [], self.NOW))
        self.in_('zh')
        self.assertIn('===回复===', agent.task([('Iris', 'q')], [], [], self.NOW))

    def test_what_is_not_said_is_in_the_english_task_too(self):
        en = agent.task([('Iris', 'q')], [], [], self.NOW, code='en', unsaid=agent.UNSAID_EN)
        self.assertIn("Below is what I don't tell teammates", en)
        self.assertIn('Passwords, keys, tokens and verification codes', en)

    def test_the_english_marks_are_read(self):
        got = agent.parse('Here you go\n===Reply===\nThursday.\nSecond line.\n===Not sure===\n- The time zone\n- none\n'
                          '===Sources used===\n- Page A | https://x/a\n')
        self.assertEqual(got, {'text': 'Thursday.\nSecond line.', 'unsure': ['The time zone'], 'sources': ['Page A | https://x/a']})
        self.assertEqual(agent.parse('===reply===\nok\n===NOT SURE===\n- None\n===sources used===\n- none')['unsure'], [])

    def test_the_chinese_marks_are_read_as_before(self):
        got = agent.parse('===回复===\n周四。\n===拿不准===\n- 无\n===用到的资料===\n- 页面 | https://x')
        self.assertEqual(got, {'text': '周四。', 'unsure': [], 'sources': ['页面 | https://x']})

    def test_a_reply_without_its_parts_is_said_so_in_its_owners_language(self):
        self.in_('en')
        self.assertTrue(agent.parse('no form at all')['unsure'][0].startswith("The assistant didn't keep"))
        self.in_('zh')
        self.assertEqual(agent.parse('no form at all')['unsure'], [agent.UNMARKED])

    def test_the_default_of_what_is_not_said_is_in_english_for_english(self):
        self.in_('en')
        self.assertEqual(agent.default_unsaid(), agent.UNSAID_EN)
        self.in_('zh')
        self.assertEqual(agent.default_unsaid(), agent.UNSAID)
        self.assertTrue(agent.is_default_unsaid(agent.UNSAID_EN) and agent.is_default_unsaid(agent.UNSAID))
        self.assertFalse(agent.is_default_unsaid('Only this'))

    def test_the_kinds_and_the_tools_are_said_in_english(self):
        self.in_('en')
        self.assertEqual(lang.t(dict(tools.SOURCES)['localdocs']), 'Local folders')
        x = models.shown(dict(models.INFO['qwen'], tool='qwen', models=[models._named('', lang.N_('默认'))]))
        self.assertTrue(x['by'].startswith('Made by'))
        self.assertTrue(x['sign_in'].startswith('Open Terminal, type qwen'))
        self.in_('zh')
        self.assertEqual(models.shown(x)['models'][0]['name'], '默认')        # said again in the language of now
        self.in_('en')
        self.assertEqual(connections.preset('jira')['name'], 'Company Jira')
        with self.assertRaises(connections.SiteError) as e:
            connections.base('jira', 'ftp://x')
        self.assertIn('https://', str(e.exception))
        self.assertNotRegex(str(e.exception), r'[一-鿿]')


if __name__ == '__main__':
    unittest.main()
