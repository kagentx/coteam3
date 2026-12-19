"""The app's own page server: who it answers."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from coteam3 import server  # noqa: E402
from coteam3.app import App  # noqa: E402


class Page(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App(os.path.join(self.tmp.name, 'state'), os.path.join(self.tmp.name, 'home'))
        self.httpd = server.serve(self.app, 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, method, path, body=None, headers=None):
        data = json.dumps(body).encode('utf-8') if body is not None else None
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path), data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode('utf-8')
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode('utf-8')

    def test_the_page_gets_its_state_and_a_click_is_done(self):
        status, text = self.call('GET', '/api/state')
        self.assertEqual((status, json.loads(text)['stage']), (200, 'login'))
        status, text = self.call('POST', '/api/login-start', {'email': 'not an address', 'relay': 'http://127.0.0.1:9'},
                                 {'Content-Type': 'application/json', 'Origin': 'http://127.0.0.1:%d' % self.port})
        self.assertIn(status, (400, 502))
        self.assertEqual(self.call('GET', '/api/nothing')[0], 404)

    def test_a_page_from_elsewhere_changes_nothing(self):
        body = {'email': 'mia.lin@example.com', 'relay': 'http://127.0.0.1:9'}
        self.assertEqual(self.call('POST', '/api/login-start', body, {'Content-Type': 'application/json', 'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(self.call('POST', '/api/login-start', body, {'Content-Type': 'text/plain'})[0], 403)      # what a form may send
        self.assertEqual(self.call('GET', '/api/state', headers={'Host': 'evil.example:%d' % self.port})[0], 403)   # a name that resolves here

    def test_files_come_from_its_own_folder_only(self):
        self.assertEqual(self.call('GET', '/')[0], 200)
        self.assertEqual(self.call('GET', '/../app.py')[0], 404)
        self.assertEqual(self.call('GET', '/%2e%2e/app.py')[0], 404)


if __name__ == '__main__':
    unittest.main()
