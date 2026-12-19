"""What its owner does not say to colleagues: a list of lines on this computer, the default one until they save their
own. It goes into every draft's task, and a reply that would need it waits for its owner (the agent says so among
what it is not sure of)."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flow import ALEX, MIA, Fixture  # noqa: E402
from coteam3 import agent  # noqa: E402


class Unsaid(Fixture):
    def asked(self, alex, mia, text='你最近在做什么'):
        alex.ask({'to': MIA, 'text': text})
        mia.tick(time.time())
        return self.prompts[-1]

    def test_the_default_holds_until_one_saves_ones_own(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        s = mia.state()
        self.assertEqual((s['unsaid'], s['unsaid_default']), (agent.UNSAID, agent.UNSAID))
        prompt = self.asked(alex, mia)
        for piece in ('下面是我不对同事说的事', '  · 和工作无关的个人事情：家人、健康、私人行程、业余项目',
                      '回答要用到你设的「不说的事」', '  · 回答要用到下面那份「我不对同事说的事」。'):
            self.assertIn(piece, prompt)

    def test_ones_own_list_cleared_or_the_default_again(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        self.assertEqual(mia.handle('POST', 'unsaid', {}, {'text': '- 客户的报价和合同金额\n\n密码  \n'}),
                         (200, {'ok': True, 'unsaid': '- 客户的报价和合同金额\n\n密码'}))
        prompt = self.asked(alex, mia)
        self.assertIn('  · 客户的报价和合同金额\n  · 密码\n', prompt)
        self.assertNotIn('业余项目', prompt)
        self.assertEqual(mia.handle('POST', 'unsaid', {}, {'text': ''}), (200, {'ok': True, 'unsaid': ''}))
        prompt = self.asked(alex, mia, '那下周呢')
        self.assertNotIn('不对同事说的事', prompt)
        self.assertNotIn('不说的事', prompt)
        # the default written again is the default: kept as none of one's own, so a later default reaches them
        self.assertEqual(mia.handle('POST', 'unsaid', {}, {'text': agent.UNSAID + '\n'})[0], 200)
        self.assertNotIn('unsaid', mia.local)
        self.assertEqual(mia.state()['unsaid'], agent.UNSAID)

    def test_what_is_refused(self):
        mia = self.person(MIA)
        self.all(mia)
        for bad in ({}, {'text': None}, {'text': ['密码']}, {'text': '密' * 2001}):
            self.assertEqual(mia.handle('POST', 'unsaid', {}, bad)[0], 400, bad)
        self.assertEqual(mia.state()['unsaid'], agent.UNSAID)


class Lines(Fixture):
    def test_the_marks_of_a_list_are_not_kept(self):
        self.assertEqual(agent.unsaid_lines('- 甲\n* 乙\n1. 丙\n2、丁\n  \n· 戊'), ['甲', '乙', '丙', '丁', '戊'])
        self.assertEqual(agent.task([('A', '问')], [], [], time.time(), unsaid='').count('不说的事'), 0)


if __name__ == '__main__':
    import unittest
    unittest.main()
