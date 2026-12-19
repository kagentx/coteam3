"""Answers without their owner: someone who switched the confirming off has a draft their agent is sure of sent as
it is, marked for both sides. Everything the agent is not sure of still waits for them, as it does for everyone else."""
import os
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flow import ALEX, MIA, Fixture  # noqa: E402
from coteam3 import runner, talk  # noqa: E402
from coteam3.app import App  # noqa: E402

SURE = '===回复===\n周四上线。\n===拿不准===\n- 无\n===用到的资料===\n- 无'
UNSURE = '===回复===\n周四上线。\n===拿不准===\n- 压测结果只有一处依据\n===用到的资料===\n- 无'


class AutoSend(Fixture):
    def setUp(self):
        super().setUp()
        self.says = []                  # what the assistant answers next, one for each session; then SURE
        self.during = None              # something that happens while a draft is being written, once
        self.sessions = 0

        def run(model, prompt, cwd, server, tools, resume=''):
            self.sessions += 1
            self.prompts.append(prompt)
            if self.during:
                fn, self.during = self.during, None
                fn()
            said = self.says.pop(0) if self.says else SURE
            return dict({'text': SURE, 'denied': [], 'cost': None, 'seconds': 1.0, 'error': '', 'session': resume or 'session-%d' % self.sessions},
                        **(said if isinstance(said, dict) else {'text': said}))
        patch = mock.patch.object(runner, 'claude', side_effect=run)
        patch.start()
        self.addCleanup(patch.stop)

    def two(self, off=True):
        """Alex and Mia, each seen by the other; Mia switched the confirming off."""
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        if off:
            self.assertEqual(mia.handle('POST', 'confirm-first', {}, {'on': False}), (200, {'ok': True}))
        return alex, mia

    def asked(self, alex, mia, text='下周还按周四上线吗？'):
        cid = alex.ask({'to': MIA, 'text': text})[1]['id']
        mia.tick(time.time())
        alex.tick(time.time())
        return cid

    def waits(self, alex, mia, cid, held):
        """The draft waits for Mia as it would without the switch, and Alex has no answer."""
        view = mia.conv_view(cid)[1]
        self.assertEqual((view['draft']['working'], view['draft']['held']), (False, held))
        self.assertEqual(mia.state()['need'], 1)
        self.assertEqual([m['kind'] for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a'], [])
        self.assertNotIn('auto', [e['kind'] for e in mia.badge()['events']])

    def test_nothing_changes_for_someone_who_did_not_touch_it(self):
        alex, mia = self.two(off=False)
        self.assertTrue(mia.state()['confirm'])
        self.assertFalse(alex.thread_view(MIA)[1]['auto'])
        cid = self.asked(alex, mia)
        view = mia.conv_view(cid)[1]
        self.assertEqual((view['draft']['text'], view['draft']['unsure'], view['draft']['held']), ('周四上线。', [], ''))
        self.assertEqual((mia.state()['need'], alex.conv_view(cid)[1]['state']), (1, 'drafted'))
        self.assertEqual([e['kind'] for e in mia.badge()['events']], ['draft'])
        mia.confirm({'id': cid, 'kind': 'answered', 'text': '周四上线。'})
        alex.tick(time.time())
        self.assertEqual([m['auto'] for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a'], [False])
        self.assertEqual([e['answer'] for e in alex.badge()['events']], ['answered'])

    def test_a_draft_the_agent_is_sure_of_is_sent_and_marked_for_both(self):
        alex, mia = self.two()
        cid = self.asked(alex, mia)
        seen = alex.conv_view(cid)[1]
        self.assertEqual(seen['state'], 'answered')
        self.assertEqual([(m['kind'], m['text'], m.get('auto')) for m in seen['messages']],
                         [('q', '下周还按周四上线吗？', None), ('a', '周四上线。', True)])
        self.assertEqual([(m['answer'], m['auto']) for m in alex.thread_view(MIA)[1]['messages'] if m['kind'] == 'a'], [('answered', True)])
        hers = mia.thread_view(ALEX)[1]                 # on her side: the same mark, nothing waits, and she can still correct it
        self.assertEqual([(m['kind'], m.get('auto'), m['again']) for m in hers['messages']], [('q', None, True), ('a', True, False)])
        self.assertEqual((hers['zones'], mia.state()['need']), ([], 0))
        self.assertEqual([(e['kind'], e['who'], e['peer']) for e in mia.badge()['events']], [('auto', 'Alex Chen', 'alex-chen-example-com')])
        self.assertEqual([(e['kind'], e['who'], e['answer']) for e in alex.badge()['events']], [('answer', 'Mia Lin', 'auto')])
        self.assertEqual(mia.confirm({'id': cid, 'kind': 'answered', 'text': '再发一次'})[0], 409)        # one question, one answer
        mia.tick(time.time())
        self.assertEqual(self.sessions, 1)              # and it is not drafted again

    def test_what_the_agent_is_not_sure_of_waits(self):
        alex, mia = self.two()
        self.says = [UNSURE]
        self.waits(alex, mia, self.asked(alex, mia), 'unsure')
        self.assertEqual([(e['kind'], e['unsure']) for e in mia.badge()['events']], [('draft', 1)])

    def test_a_draft_not_in_the_asked_form_waits(self):
        """An assistant that did not write the three parts says nothing of what it was unsure of: it is not sent."""
        alex, mia = self.two()
        self.says = ['我查了一下，周四上线。不过压测报告我没打开。']
        cid = self.asked(alex, mia)
        self.waits(alex, mia, cid, 'unsure')
        self.assertEqual(mia.conv_view(cid)[1]['draft']['text'], '我查了一下，周四上线。不过压测报告我没打开。')

    def test_a_question_no_draft_could_be_written_for_waits(self):
        alex, mia = self.two()
        self.says = [{'text': '', 'error': '模型不在'}]
        cid = self.asked(alex, mia)
        self.waits(alex, mia, cid, 'empty')
        self.assertEqual(alex.conv_view(cid)[1]['state'], 'failed')
        self.assertEqual([e['kind'] for e in mia.badge()['events']], ['manual'])

    def test_without_an_assistant_its_owner_writes_the_answer(self):
        alex, mia = self.two()
        with mock.patch('coteam3.models.exe', return_value=''):
            cid = self.asked(alex, mia)
        self.waits(alex, mia, cid, 'empty')

    def test_a_draft_with_something_that_was_not_allowed_waits(self):
        alex, mia = self.two()
        self.says = [{'denied': ['Bash']}]
        self.waits(alex, mia, self.asked(alex, mia), 'denied')

    def test_a_question_asked_while_the_draft_was_written_gets_its_own_draft(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        self.during = lambda: alex.follow({'id': cid, 'text': '压测谁负责？'})
        self.says = [SURE, UNSURE]                      # the first one is sure and goes out; the second waits for her
        mia.tick(time.time())
        alex.tick(time.time())
        self.assertEqual(self.sessions, 2)
        self.assertEqual(self.answers(alex, cid), [(1, True)])
        zones = mia.thread_view(ALEX)[1]['zones']
        self.assertEqual([(z['questions'], z['draft']['held']) for z in zones], [(['压测谁负责？'], 'unsure')])
        self.assertEqual([(e['kind'], e.get('unsure')) for e in mia.badge()['events']], [('auto', None), ('draft', 1)])

    def test_then_each_question_gets_its_own_answer(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        self.during = lambda: alex.follow({'id': cid, 'text': '压测谁负责？'})
        told = self.told(mia)
        mia.tick(time.time())
        alex.tick(time.time())
        self.assertEqual(self.answers(alex, cid), [(1, True), (1, True)])
        self.assertEqual([e['kind'] for e in mia.badge()['events']], ['auto', 'auto'])
        self.assertNotIn('drafted', told)

    def told(self, app):
        """How far `app` says it is, to the asker, from now on: the states in order."""
        states, real = [], app._status
        patch = mock.patch.object(app, '_status', side_effect=lambda cid, qid, state: (states.append(state), real(cid, qid, state))[1])
        patch.start()
        self.addCleanup(patch.stop)
        return states

    def last_question(self, alex, cid):
        return [m for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'q'][-1]['id']

    def first_question(self, alex, cid):
        return [m for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'q'][0]['id']

    def answers(self, alex, cid):
        return [(len(m['covers']), m['auto']) for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a']

    def test_a_question_taken_back_while_its_draft_is_written_gets_no_answer(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        alex.follow({'id': cid, 'text': '压测谁负责？'})
        self.during = lambda: (alex.delete({'ids': [self.first_question(alex, cid)]}), mia.box.sync(), mia._withdrawn())
        mia.tick(time.time())
        alex.tick(time.time())
        self.assertEqual((self.sessions, self.answers(alex, cid)), (2, [(1, True)]))       # the one that is left
        self.assertEqual([m['text'] for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'q'], ['压测谁负责？'])
        self.assertEqual([e['kind'] for e in mia.badge()['events']], ['auto'])

    def test_why_a_draft_waits(self):
        alex, mia = self.two()
        self.says = [UNSURE]
        cid = self.asked(alex, mia)
        alex.follow({'id': cid, 'text': '压测谁负责？'})
        mia.box.sync()
        conv, out = mia._conv(cid), {'text': '周四上线。', 'unsure': [], 'denied': []}
        one, two = [q['id'] for q in talk.pending(conv)]
        self.assertEqual([mia._hold(conv, qid, out, None) for qid in (one, two, 'x')], ['', '', 'gone'])
        self.assertEqual(mia._hold(conv, two, out, {'text': '', 'ask': '只留结论'}), 'redo')
        self.assertEqual(mia._hold(conv, one, dict(out, unsure=['?']), None), 'unsure')

    def test_switched_on_while_the_draft_was_written_it_waits(self):
        alex, mia = self.two()
        self.during = lambda: mia.handle('POST', 'confirm-first', {}, {'on': True})
        cid = self.asked(alex, mia)
        self.assertEqual(self.sessions, 1)
        self.waits(alex, mia, cid, '')

    NOTHING = {'text': '', 'error': '模型不在'}

    def off_meanwhile(self, said, held):
        alex, mia = self.two(off=False)
        self.says = [said]
        self.during = lambda: mia.handle('POST', 'confirm-first', {}, {'on': False})
        self.waits(alex, mia, self.asked(alex, mia), held)

    def test_switched_off_while_the_draft_was_written_what_it_is_not_sure_of_waits(self):
        self.off_meanwhile(UNSURE, 'unsure')

    def test_switched_off_while_the_draft_was_written_no_empty_answer_is_sent(self):
        self.off_meanwhile(self.NOTHING, 'empty')

    def off_in_the_last_moment(self, said):
        """Switched off in the very moment a draft is finished: nothing is sent that _hold did not look at."""
        alex, mia = self.two(off=False)
        self.says, real, n = [said], mia.confirm_first, []

        def first():
            n.append(1)
            if len(n) == 1:             # the first look says "confirm"; a click switches it off right after
                mia.local['confirm'] = False
                return True
            return real()
        with mock.patch.object(mia, 'confirm_first', side_effect=first):
            cid = self.asked(alex, mia)
        view = mia.conv_view(cid)[1]
        self.assertFalse(view['draft']['working'])
        self.assertEqual((mia.state()['need'], self.answers(alex, cid)), (1, []))
        return mia, cid, view['draft']['covers']

    def test_the_switch_is_read_once_so_what_it_is_not_sure_of_waits(self):
        self.off_in_the_last_moment(UNSURE)

    def test_the_switch_is_read_once_and_nothing_empty_is_ever_sent(self):
        mia, cid, ids = self.off_in_the_last_moment(self.NOTHING)
        with mia.lock:
            mia.local['drafts'][ids[0]].update(working=True, at=5)
        self.assertFalse(mia._send_unseen(cid, ids[0], 5, ''))
        self.assertTrue(mia._send_unseen(cid, ids[0], 5, '周四上线。'))         # (the same call with something to send is sent)

    # ---- one question, one answer: what is looked at again under the lock ----
    def before_sending(self, mia, fn, at=0):
        """fn happens in the moment between the look at a finished draft (_hold) and its sending."""
        real = mia._send_unseen

        def send(cid, qid, now, text):
            fn()
            return real(cid, qid, now + at, text)
        patch = mock.patch.object(mia, '_send_unseen', side_effect=send)
        patch.start()
        self.addCleanup(patch.stop)

    def test_switched_on_in_the_last_moment_nothing_is_sent(self):
        alex, mia = self.two()
        self.before_sending(mia, lambda: mia.handle('POST', 'confirm-first', {}, {'on': True}))
        cid = self.asked(alex, mia)
        self.assertEqual((self.answers(alex, cid), mia.state()['need']), ([], 1))
        self.assertEqual([e['kind'] for e in mia.badge()['events']], ['draft'])

    def test_a_draft_that_is_no_longer_the_one_being_written_is_not_sent(self):
        alex, mia = self.two()
        self.before_sending(mia, lambda: None, at=-1)
        cid = self.asked(alex, mia)
        self.assertEqual((self.answers(alex, cid), mia.state()['need']), ([], 1))

    def test_a_question_asked_in_the_last_moment_is_not_left_out(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        self.before_sending(mia, lambda: self.sessions == 1 and (alex.follow({'id': cid, 'text': '压测谁负责？'}), mia.box.sync()))
        mia.tick(time.time())
        alex.tick(time.time())
        self.assertEqual((self.sessions, self.answers(alex, cid)), (2, [(1, True), (1, True)]))      # each on its own
        self.assertEqual([e['kind'] for e in mia.badge()['events']], ['auto', 'auto'])

    def test_confirmed_in_the_last_moment_there_is_one_answer_and_no_draft(self):
        alex, mia = self.two()
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        self.before_sending(mia, lambda: self.assertEqual(mia.confirm({'id': cid, 'kind': 'answered', 'text': '我自己答'})[0], 200))
        mia.tick(time.time())
        alex.tick(time.time())
        self.assertEqual([(m['text'], m['auto']) for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a'], [('我自己答', False)])
        self.assertEqual((mia.state()['need'], mia.local['drafts'], [e['kind'] for e in mia.badge()['events']]), (0, {}, []))

    def test_sent_in_the_moment_its_owner_confirms_there_is_one_answer(self):
        alex, mia = self.two()
        self.says = [UNSURE]
        cid = self.asked(alex, mia)
        real, n = talk.pending, []

        def pending(conv):
            out = real(conv)
            n.append(1)
            if len(n) == 1:             # right after confirm looked, and before it takes the lock: the agent's answer
                mia._answer(cid, '周四上线。', 'answered', [q['id'] for q in out], auto=True)
            return out
        with mock.patch('coteam3.app.talk.pending', side_effect=pending):
            self.assertEqual(mia.confirm({'id': cid, 'kind': 'answered', 'text': '再发一次'})[0], 409)
        mia.tick(time.time())
        alex.tick(time.time())
        self.assertEqual([(m['text'], m['auto']) for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a'], [('周四上线。', True)])

    # ---- what its owner asked to see stays theirs to see ----
    def test_written_again_then_a_question_is_added_it_still_waits(self):
        alex, mia = self.two()
        self.says = [UNSURE]
        cid = self.asked(alex, mia)
        self.assertEqual(mia.revise({'id': cid, 'ask': '只留结论'})[0], 200)
        self.waits(alex, mia, cid, 'redo')
        alex.follow({'id': cid, 'text': '压测谁负责？'})         # she has not looked yet, and Alex asks on
        mia.tick(time.time())
        alex.tick(time.time())
        self.assertEqual(self.sessions, 3)
        self.assertEqual(mia.conv_view(cid)[1]['draft']['held'], 'redo')          # hers still waits for her
        self.assertEqual(self.answers(alex, cid), [(1, True)])                    # the new one is answered on its own
        self.assertEqual([z['questions'] for z in mia.thread_view(ALEX)[1]['zones']], [['下周还按周四上线吗？']])

    def test_a_question_added_while_it_is_written_again_and_what_was_wanted_is_kept(self):
        alex, mia = self.two()
        self.says = [UNSURE]
        cid = self.asked(alex, mia)
        self.during = lambda: alex.follow({'id': cid, 'text': '压测谁负责？'})
        self.assertEqual(mia.revise({'id': cid, 'ask': '只留结论'})[0], 200)
        alex.tick(time.time())
        self.assertEqual(self.sessions, 3)
        self.assertEqual(['只留结论' in p for p in self.prompts], [False, True, False])      # for the one it was wanted for
        self.assertEqual(mia.conv_view(cid)[1]['draft']['held'], 'redo')
        self.assertEqual(mia.local['redo'], {})

    def test_once_she_dealt_with_it_the_next_question_is_answered_without_her(self):
        alex, mia = self.two()
        self.says = [UNSURE]
        cid = self.asked(alex, mia)
        mia.revise({'id': cid, 'ask': '只留结论'})
        self.assertEqual(mia.confirm({'id': cid, 'kind': 'answered', 'text': '周四。'})[0], 200)
        self.assertEqual((mia.local['see'], mia.local['redo']), ({}, {}))
        self.asked(alex, mia, '压测谁负责？')
        self.assertEqual([(m['text'], m['auto']) for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a'],
                         [('周四。', False), ('周四上线。', True)])

    def test_the_app_closed_while_it_was_written_again_it_still_waits(self):
        alex, mia = self.two()
        self.says = [UNSURE]
        cid = self.asked(alex, mia)

        class Closed(BaseException):
            pass

        def closed():
            mia._keep()                 # anything the page does meanwhile writes what is kept on this computer
            raise Closed()
        self.during = closed                # (the draft is written in a thread of its own: it ends there)
        self.assertEqual(mia.revise({'id': cid, 'ask': '只留结论'})[0], 200)
        again = App(mia.dir, mia.home)
        again.kick, again.aside = (lambda: again._work(time.time())), (lambda fn: fn())
        again.tick(time.time())
        alex.tick(time.time())
        self.assertEqual(self.sessions, 3)
        self.assertIn('只留结论', self.prompts[-1])
        self.waits(alex, again, cid, 'redo')

    # ---- the switch itself, and what the page says of answers that went out ----
    def test_only_a_plain_yes_or_no_changes_the_switch(self):
        alex, mia = self.two(off=False)
        for on in (True, False):
            self.assertEqual(mia.handle('POST', 'confirm-first', {}, {'on': on})[0], 200)
            for bad in ({}, {'on': None}, {'on': 0}, {'on': ''}, {'on': 'false'}, {'on': 1}):
                self.assertEqual(mia.handle('POST', 'confirm-first', {}, bad)[0], 400, bad)
                self.assertEqual(mia.state()['confirm'], on, bad)

    def unseen(self, mia):
        return {c['name']: c['sent_unseen'] for c in mia.state()['colleagues']}

    def test_her_page_says_an_answer_went_out_until_she_looked(self):
        alex, mia = self.two()
        cid = self.asked(alex, mia)
        self.assertEqual(self.unseen(mia), {'Alex Chen': 1, 'Mia Lin': 0})
        self.assertEqual(App(mia.dir, mia.home).local['unseen'], {'alex-chen-example-com': [mia.conv_view(cid)[1]['messages'][1]['id']]})
        self.assertEqual(self.unseen(alex), {'Alex Chen': 0, 'Mia Lin': 0})        # hers alone
        self.assertEqual(mia.handle('POST', 'seen', {}, {'with': 'alex-chen-example-com'}), (200, {'ok': True}))
        self.assertEqual(self.unseen(mia), {'Alex Chen': 0, 'Mia Lin': 0})

    def test_not_for_an_answer_she_corrects_or_deletes_or_confirmed(self):
        alex, mia = self.two()
        cid = self.asked(alex, mia)
        q, a = mia.conv_view(cid)[1]['messages']
        self.assertEqual(mia.again({'id': cid, 'q': q['id']})[0], 200)
        self.assertEqual(self.unseen(mia)['Alex Chen'], 0)
        self.assertEqual(mia.confirm({'id': cid, 'kind': 'answered', 'text': '改到周五。'})[0], 200)
        self.assertEqual(self.unseen(mia)['Alex Chen'], 0)
        self.asked(alex, mia, '压测谁负责？')
        self.assertEqual(self.unseen(mia)['Alex Chen'], 1)
        mia.delete({'ids': [mia.conv_view(cid)[1]['messages'][-1]['id']]})
        self.assertEqual((self.unseen(mia)['Alex Chen'], mia.local['unseen']), (0, {}))

    def test_the_page_knows_a_draft_being_written_is_one_she_asked_for(self):
        alex, mia = self.two()
        self.says, seen = [UNSURE], []
        self.during = lambda: seen.append(mia.thread_view(ALEX)[1]['zones'][0]['draft'])
        cid = self.asked(alex, mia)
        self.during = lambda: seen.append(mia.thread_view(ALEX)[1]['zones'][0]['draft'])
        mia.revise({'id': cid, 'ask': '只留结论'})
        self.assertEqual([(d['working'], d['redo']) for d in seen], [(True, False), (True, True)])
        self.assertFalse(mia.thread_view(ALEX)[1]['zones'][0]['draft']['redo'])

    def test_an_answer_its_owner_asked_for_again_waits_for_them(self):
        alex, mia = self.two()
        cid = self.asked(alex, mia)
        qid = mia.conv_view(cid)[1]['messages'][0]['id']
        self.assertEqual(mia.again({'id': cid, 'q': qid})[0], 200)      # "answer again": she asked to see it
        alex.tick(time.time())
        self.waits_again(alex, mia, cid)
        self.assertEqual(mia.confirm({'id': cid, 'kind': 'answered', 'text': '改到周五。'})[0], 200)
        alex.tick(time.time())
        self.assertEqual([(m['text'], m['auto']) for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a'],
                         [('周四上线。', True), ('改到周五。', False)])

    def waits_again(self, alex, mia, cid):
        view = mia.conv_view(cid)[1]
        self.assertEqual((view['draft']['working'], view['draft']['held'], mia.state()['need']), (False, 'redo', 1))
        self.assertEqual(len([m for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a']), 1)

    def test_also_when_the_answer_it_replaces_was_deleted(self):
        alex, mia = self.two()
        cid = self.asked(alex, mia)
        q, a = mia.conv_view(cid)[1]['messages']
        mia.delete({'ids': [a['id']]})
        self.assertEqual(mia.again({'id': cid, 'q': q['id']})[0], 200)  # nothing to improve and nothing asked for: still hers to see
        view = mia.conv_view(cid)[1]
        self.assertEqual((view['draft']['held'], mia.state()['need']), ('redo', 1))

    def test_a_draft_its_owner_had_written_again_waits_for_them(self):
        alex, mia = self.two()
        self.says = [UNSURE]
        cid = self.asked(alex, mia)
        self.assertEqual(mia.revise({'id': cid, 'ask': '只留结论'})[0], 200)       # "write it again", and this time it is sure
        alex.tick(time.time())
        self.assertEqual(self.sessions, 2)
        self.waits(alex, mia, cid, 'redo')

    def test_the_setting_is_kept_on_this_computer(self):
        alex, mia = self.two()
        self.assertFalse(mia.state()['confirm'])
        again = App(mia.dir, mia.home)                  # the app is opened again
        self.assertFalse(again.confirm_first())
        self.assertFalse(again.state()['confirm'])
        self.assertTrue(alex.state()['confirm'])        # hers alone
        self.assertEqual(self.computer('sam.wu@example.com').handle('POST', 'confirm-first', {}, {'on': False})[0], 409)   # not before logging in

    def test_switched_on_again_drafts_wait_again(self):
        alex, mia = self.two()
        first = self.asked(alex, mia)
        self.assertEqual(mia.handle('POST', 'confirm-first', {}, {'on': True})[0], 200)
        self.assertTrue(mia.state()['confirm'])
        cid = self.asked(alex, mia, '压测谁负责？')
        self.assertEqual(first, cid)
        view = mia.conv_view(cid)[1]
        self.assertEqual((view['draft']['text'], view['draft']['held'], mia.state()['need']), ('周四上线。', '', 1))
        self.assertEqual(len([m for m in alex.conv_view(cid)[1]['messages'] if m['kind'] == 'a']), 1)

    def test_colleagues_see_how_this_agent_answers_before_they_ask(self):
        alex, mia = self.two()
        alex.tick(time.time())
        self.assertTrue(alex.thread_view(MIA)[1]['auto'])
        self.assertEqual({c['name']: c['auto'] for c in alex.state()['colleagues']}, {'Mia Lin': True, 'Alex Chen': False})
        mia.handle('POST', 'confirm-first', {}, {'on': True})
        alex.tick(time.time())
        self.assertFalse(alex.thread_view(MIA)[1]['auto'])

    def test_asking_oneself_is_answered_the_same_way(self):
        alex = self.person(ALEX)
        alex.tick(time.time())
        alex.handle('POST', 'confirm-first', {}, {'on': False})
        cid = alex.ask({'to': ALEX, 'text': '我上周定了什么？'})[1]['id']
        self.assertEqual([(m['kind'], m.get('auto')) for m in alex.conv_view(cid)[1]['messages']], [('q', None), ('a', True)])
        self.assertEqual([e['kind'] for e in alex.badge()['events']], ['auto'])


if __name__ == '__main__':
    import unittest
    unittest.main()
