"""The app's side of the relay: two people's copies of the shared place, kept in step through a relay that runs here."""
import os
import re
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, os.path.join(ROOT, 'relay'))
sys.path.insert(0, ROOT)
import server as relay_server  # noqa: E402
from coteam3 import relaybox  # noqa: E402

PAIR = 'conv/p-alex-chen-example-com--mia-lin-example-com/'
ALEX = 'alex-chen-example-com'          # alex.chen@example.com's user id in these tests (readable_ids)


def readable_ids(relay):
    """User ids that read like the address: alex.chen@example.com is alex-chen-example-com (the relay makes random ones)."""
    relay._new_id = lambda email: re.sub(r'[^a-z0-9]+', '-', email.lower()).strip('-')


def Q(n, by=ALEX):
    return {'id': str(n), 'by': by, 'n': n}




class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.mail = relay_server.DevMail(quiet=True)
        self.relay = relay_server.Relay(os.path.join(self.dir.name, 'relay.db'), self.mail, code_gap=0)
        readable_ids(self.relay)
        self.server = relay_server.serve(self.relay, port=0)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.team = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.relay.db.close()
        self.dir.cleanup()

    def person(self, email):
        """Logs in the way the app does and gets a box of their own. The first one makes the team and invites the rest."""
        c = relaybox.Client(self.url)
        c.start(email)
        c.finish(email, re.search(r'\b(\d{6})\b', [m for m in self.mail.sent if m['to'] == email][-1]['text']).group(1))
        if self.team is None:
            self.team, self.admin = c.create('Release crew')['id'], c
            view = c.team(self.team)
        else:
            self.admin.invite(self.team, [email])
            view = c.join(self.team)
        return relaybox.RelayBox(os.path.join(self.dir.name, view['me']['slug']), c, self.team, view['me']['slug'])


class Boxes(Case):
    def test_what_one_writes_the_other_reads_and_a_third_does_not(self):
        alex, mia, sam = self.person('alex.chen@example.com'), self.person('mia.lin@example.com'), self.person('sam.wu@example.com')
        self.assertTrue(alex.save({PAIR + 'meta.json': {'id': 'p', 'from': ALEX}, PAIR + 'q-1.json': Q(1)}))
        self.assertTrue(mia.sync())
        self.assertEqual(mia.read(PAIR + 'q-1.json'), Q(1))
        self.assertEqual(mia.find('conv/*/q-*.json'), [PAIR + 'q-1.json'])
        self.assertFalse(sam.sync())
        self.assertEqual(sam.find('conv/*/*.json'), [])

    def test_taking_a_file_away_takes_it_away_over_there(self):
        alex, mia = self.person('alex.chen@example.com'), self.person('mia.lin@example.com')
        alex.save({PAIR + 'q-1.json': Q(1), PAIR + 'q-2.json': Q(2)})
        mia.sync()
        mia.save({}, remove=[PAIR + 'q-1.json'])
        alex.sync()
        self.assertEqual(alex.find('conv/*/q-*.json'), [PAIR + 'q-2.json'])

    def test_what_is_written_offline_goes_out_with_the_next_sync_that_gets_through(self):
        alex, mia = self.person('alex.chen@example.com'), self.person('mia.lin@example.com')
        there, alex.client.url = alex.client.url, 'http://127.0.0.1:9'            # nothing listens there
        self.assertFalse(alex.save({PAIR + 'q-1.json': Q(1)}))
        self.assertTrue(alex.unsent and alex.error)
        self.assertEqual(alex.read(PAIR + 'q-1.json'), Q(1))                   # here it is, all the same
        alex.client.url = there
        alex.sync()
        self.assertFalse(alex.unsent)
        mia.sync()
        self.assertEqual(mia.read(PAIR + 'q-1.json'), Q(1))

    def test_what_waits_is_still_there_after_the_app_is_opened_again(self):
        alex = self.person('alex.chen@example.com')
        alex.save({PAIR.replace('mia-lin', 'alex-chen') + 'q-1.json': Q(1)}, send=False)
        again = relaybox.RelayBox(alex.path, alex.client, self.team, alex.slug)
        self.assertTrue(again.unsent)
        again.sync()
        self.assertFalse(again.unsent)

    def test_the_copy_of_another_team_is_put_aside_not_mixed_in(self):
        alex = self.person('alex.chen@example.com')
        mine = PAIR.replace('mia-lin', 'alex-chen') + 'q-1.json'
        alex.save({mine: Q(1)})
        other = alex.client.create('Another team')['id']
        box = relaybox.RelayBox(alex.path, alex.client, other, alex.slug)
        self.assertEqual(box.find('conv/*/*.json'), [])
        self.assertFalse(box.unsent)
        self.assertEqual(len([d for d in os.listdir(self.dir.name) if '.was-' in d]), 1)

    def test_what_the_relay_will_not_take_is_dropped_and_said_instead_of_blocking_the_rest(self):
        alex, mia, sam = self.person('alex.chen@example.com'), self.person('mia.lin@example.com'), self.person('sam.wu@example.com')
        sam.save({PAIR + 'q-9.json': Q(9)}, send=False)                        # not his conversation
        sam.save({'presence/sam-wu-example-com.json': {'name': 'Sam'}}, send=False)
        sam.sync()
        self.assertEqual([d['code'] for d in sam.dropped], ['not_yours'])
        self.assertFalse(sam.unsent)
        alex.sync()
        self.assertEqual([c['name'] for c in alex.presence()], ['Sam'])
        self.assertEqual(alex.find('conv/*/*.json'), [])

    def test_the_copy_counts_up_only_when_it_holds_something_else(self):
        alex, mia = self.person('alex.chen@example.com'), self.person('mia.lin@example.com')
        was = mia.rev
        mia.sync()
        self.assertEqual(mia.rev, was)
        alex.save({PAIR + 'q-1.json': Q(1)})
        mia.sync()
        self.assertEqual(mia.rev, was + 1)
        was = alex.rev
        alex.sync()                                                                 # its own file coming back
        self.assertEqual(alex.rev, was)

    def test_a_waiting_box_gets_the_question_when_it_is_asked(self):
        alex, mia = self.person('alex.chen@example.com'), self.person('mia.lin@example.com')
        mia.sync()
        got = {}

        def wait():
            began = time.time()
            got['came'], got['took'] = mia.sync(wait=10), time.time() - began

        t = threading.Thread(target=wait)
        t.start()
        time.sleep(0.3)
        alex.save({PAIR + 'q-1.json': Q(1)})
        t.join(12)
        self.assertTrue(got['came'])
        self.assertLess(got['took'], 3)

    def test_cards_and_the_list_of_the_team(self):
        alex, mia = self.person('alex.chen@example.com'), self.person('mia.lin@example.com')
        mia.client.set_device(self.team, 'mia-mac', 'Mia')
        mia.put_presence(mia.slug, {'id': mia.slug, 'name': 'Mia', 'at': 1})       # a card says its user id
        alex.sync()
        self.assertEqual(alex.presence(), [{'id': 'mia-lin-example-com', 'name': 'Mia', 'at': 1}])
        people = {m['email']: m for m in alex.roster()['members']}
        self.assertEqual((people['mia.lin@example.com']['name'], people['mia.lin@example.com']['device']), ('Mia', 'mia-mac'))
        self.assertEqual(alex.roster()['me']['role'], 'admin')


class Which(unittest.TestCase):
    def test_one_address_says_which_relay(self):
        self.assertEqual(relaybox.address('relay.example.com/'), 'https://relay.example.com')
        self.assertEqual(relaybox.address('http://10.0.0.5:8787'), 'http://10.0.0.5:8787')
        had = os.environ.pop('COTEAM3_RELAY', None)
        try:
            os.environ['COTEAM3_RELAY'] = 'https://relay.company.internal'
            self.assertEqual(relaybox.Client().url, 'https://relay.company.internal')
            del os.environ['COTEAM3_RELAY']
            if not relaybox.OFFICIAL:
                self.assertRaises(relaybox.BoxError, relaybox.address)
        finally:
            if had is not None:
                os.environ['COTEAM3_RELAY'] = had

    def test_a_wrong_code_is_a_no_and_a_dead_address_is_an_error(self):
        self.assertRaises(relaybox.BoxError, relaybox.Client('http://127.0.0.1:9').me)
        self.assertTrue(issubclass(relaybox.Refused, relaybox.BoxError))


if __name__ == '__main__':
    unittest.main()
