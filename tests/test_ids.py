"""People are user ids, made by the relay at random, never their address: in the names of files and folders here and
at the relay, and in what files say of who wrote them. A computer that kept things by address moves over once."""
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_flow import ALEX, MIA, Fixture, relay_server  # noqa: E402
from coteam3 import talk  # noqa: E402

SURE = '===回复===\n周四上线。\n===拿不准===\n- 无\n===用到的资料===\n- 无'


class RandomIds(Fixture):
    def setUp(self):
        super().setUp()
        self.relay._new_id = relay_server.Relay._new_id          # as the relay makes them: u and ten random letters

    def test_a_round_with_random_ids_names_nobody_by_address(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        a, m = alex.uid(), mia.uid()
        self.assertRegex(a, r'^u[a-z2-9]{10}$')
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']          # the page may still name them by address
        self.assertEqual(cid, 'p-%s--%s' % (a, m))
        self.assertEqual(mia.set_about({'with': ALEX, 'text': '新人'})[0], 200)
        mia.tick(time.time())
        z = mia.thread_view(ALEX)[1]['zones'][0]
        self.assertEqual(mia.confirm({'id': cid, 'q': z['q'], 'kind': 'answered', 'text': '周四。'})[0], 200)
        alex.tick(time.time())
        self.assertEqual([x['text'] for x in alex.thread_view(m)[1]['messages'] if x['kind'] == 'a'], ['周四。'])
        self.assertEqual([c['slug'] for c in alex.state()['colleagues']], [m, a])
        self.assertEqual({x['email'] for x in alex.roster_view()['members']}, {ALEX, MIA})       # the team page shows addresses
        self.assertEqual(alex.state()['id'], ALEX)
        for app in (alex, mia):
            for root, dirs, files in os.walk(app.dir):
                self.assertEqual([n for n in dirs + files if 'example' in n], [], root)       # no address in any name
            for rel in app.box.find('conv/*/*.json') + app.box.find('presence/*.json'):
                self.assertNotIn('@', json.dumps(app.box.read(rel), ensure_ascii=False), rel)      # nor in who wrote what
        self.assertTrue(os.path.isdir(os.path.join(mia.dir, 'sessions', a)) and os.path.isdir(os.path.join(mia.dir, 'people', a)))
        paths = [r['path'] for r in self.relay.rows('select path from files')]
        self.assertEqual([p for p in paths if 'example' in p], [])


class MovingOver(Fixture):
    """Alex and Mia worked with 0.1.1: everything named by a slug of their address. The relay and their app update."""

    def test_what_was_kept_by_address_moves_to_user_ids_once(self):
        alex, mia = self.person(ALEX), self.person(MIA)
        self.all(alex, mia, alex)
        cid = alex.ask({'to': MIA, 'text': '下周还按周四上线吗？'})[1]['id']
        mia.tick(time.time())
        alex.follow({'id': cid, 'text': '压测谁负责？'})
        mia.tick(time.time())
        mia.set_about({'with': ALEX, 'text': '新人，回答要细'})
        old_a, old_m = alex.key(), mia.key()
        self.assertEqual(old_a, 'alex-chen-example-com')             # how 0.1.1 named them
        ws = os.path.join(mia.dir, 'sessions', old_a, 'workspace')
        claude = os.path.join(mia.home, '.claude', 'projects', ws.replace('/', '-').replace('.', '-'))
        os.makedirs(claude)                                         # what Claude Code kept of the agent's session there
        with open(os.path.join(claude, 's.jsonl'), 'w') as f:
            f.write(json.dumps({'type': 'user', 'message': {'content': '同事 alex 问了'}}) + '\n')
        mine = os.path.join(mia.home, '.claude', 'projects', '-Users-mia-work')
        os.makedirs(mine)                                           # and something its owner did with Claude Code
        self.assertTrue(mia.kept.record(ALEX).get('id'))
        drafts = sorted(d['conv'] for d in mia.local['drafts'].values())
        self.assertEqual(drafts, [cid, cid])
        for app in (alex, mia):                                     # 0.1.1 knew no user id
            app.cfg.pop('uid', None)

        # the relay of 0.2.0 starts: random user ids, files renamed
        with self.relay.lock:
            new = {e: relay_server.Relay._new_id(e) for e in (ALEX, MIA)}
            for e, i in new.items():
                self.relay.rows('update accounts set id=? where email=?', i, e)
                self.relay.rows('update logins set user=? where value=?', i, e)
            self.relay.rows("update meta set v='' where k='ids'")
            self.relay._to_ids()
        a, m = new[ALEX], new[MIA]

        self.all(mia, alex, mia, alex)
        self.assertEqual((alex.uid(), mia.uid()), (a, m))
        self.assertEqual(mia.cfg['uid'], m)
        new_cid = 'p-%s--%s' % (a, m)
        self.assertEqual(sorted(d['conv'] for d in mia.local['drafts'].values()), [new_cid, new_cid])
        view = mia.thread_view(ALEX)[1]
        self.assertEqual([z['questions'] for z in view['zones']], [['下周还按周四上线吗？'], ['压测谁负责？']])
        self.assertEqual(view['about'], '新人，回答要细')
        self.assertFalse(os.path.exists(os.path.join(mia.dir, 'sessions', old_a)))
        self.assertEqual(mia.kept.record(a).get('id'), '')         # its session is tied to the old folder: a new one next time
        self.assertFalse(os.path.exists(claude))                    # what the assistant kept of the agent's session: gone
        self.assertTrue(os.path.exists(mine))                       # what its owner did: untouched
        self.assertEqual([p for p in os.listdir(os.path.join(mia.dir, 'box', 'conv'))], [new_cid])
        z = view['zones'][1]
        self.assertEqual(mia.confirm({'id': new_cid, 'q': z['q'], 'kind': 'answered', 'text': 'Sam。'})[0], 200)
        alex.tick(time.time())
        self.assertEqual([x['text'] for x in alex.thread_view(MIA)[1]['messages'] if x['kind'] == 'a'], ['Sam。'])
        self.assertEqual(alex.follow({'id': new_cid, 'text': '回滚呢？'})[0], 200)
        before = len(self.prompts)
        mia.tick(time.time())
        self.assertEqual(len(self.prompts), before + 1)
        self.assertIn('我们这段对话最近', self.prompts[-1])           # a new session, given the last rounds

        uid = mia.cfg['uid']                                        # and once only
        self.all(mia, alex)
        self.assertEqual(mia.cfg['uid'], uid)
        self.assertTrue(talk.slug(uid) == uid)


if __name__ == '__main__':
    unittest.main()


class Secrets(unittest.TestCase):
    """What is secret is in the keychain on a Mac, one item each; a file from before moves in once."""

    def setUp(self):
        import tempfile
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name

    def test_a_file_from_before_moves_into_the_keychain(self):
        from coteam3 import keychain, google
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_first_steps import Kept
        with open(os.path.join(self.dir, 'google.json'), 'w') as f:
            json.dump({'gmail': {'refresh_token': 'r1', 'email': 'a@b.c'}}, f)
        vault = Kept()
        doc = keychain.Doc(self.dir, 'google.json', vault=vault)
        self.assertEqual(doc.read(), {'gmail': {'refresh_token': 'r1', 'email': 'a@b.c'}})
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'google.json')))
        self.assertEqual(vault.held, {'gmail': {'refresh_token': 'r1', 'email': 'a@b.c'}})
        doc.write({})
        self.assertEqual((vault.held, doc.read()), ({}, {}))
        vault.writable = False                                       # a keychain that cannot be written: the file, as before
        doc.write({'x': 1})
        self.assertEqual(json.load(open(os.path.join(self.dir, 'google.json'))), {'x': 1})
        self.assertEqual(google.Account(self.dir).saved(), {})          # (no service named: the file, which has no connection)

    def test_without_a_keychain_it_is_the_file(self):
        from coteam3 import keychain
        doc = keychain.Doc(self.dir, 'team.json')
        doc.write({'notion_token': 's'})
        self.assertEqual(json.load(open(os.path.join(self.dir, 'team.json'))), {'notion_token': 's'})
        self.assertEqual(oct(os.stat(os.path.join(self.dir, 'team.json')).st_mode & 0o777), '0o600')

    def test_the_reader_beside_the_assistant_is_told_where_they_are(self):
        from coteam3 import runner
        self.assertEqual(runner.server_args('/f', '/h', '/l', vault='Co Team 3')[-2:], ['--vault', 'Co Team 3'])
        self.assertNotIn('--vault', runner.server_args('/f', '/h', '/l'))

    def test_what_is_left_over_goes_at_a_start(self):
        from coteam3.app import App
        state = os.path.join(self.dir, 'state')
        os.makedirs(os.path.join(state, 'work'))
        for name in ('calls-p-a--b.jsonl', 'mcp.json'):
            open(os.path.join(state, 'work', name), 'w').write('{}')
        json.dump({'drafts': {'q1': {'conv': 'p-a--b', 'covers': ['q1'], 'text': 'x'}},
                   'hits': {'q1': [{'t': 1}], 'p-a--b': [{'t': 2}]}}, open(os.path.join(state, 'local.json'), 'w'))
        app = App(state, os.path.join(self.dir, 'home'))
        self.assertEqual(os.listdir(os.path.join(state, 'work')), [])
        self.assertEqual(app.local['hits'], {'q1': [{'t': 1}]})
