"""What this computer writes down of how Co Team 3 is used, until it reaches the relay it is logged in at (never another
place). Only what happened, how long it took and whether it worked: the relay keeps nothing else (relay/server.py
EVENTS, where each kind of event and each of its fields is listed, and where anything else is turned away).

One line of JSON for each, in usage/queue.jsonl in the data folder. At most KEEP of them wait: the oldest go first.
Sending them must never stop anything else: a relay that cannot be reached is tried again at the next look."""
import json
import os
import threading
import time

KEEP, BATCH = 1000, 100


class Queue:
    def __init__(self, folder):
        self.path = os.path.join(folder, 'queue.jsonl')
        self.lock = threading.Lock()

    def add(self, name, props, at=None):
        line = json.dumps({'at': round(at or time.time(), 3), 'name': name, 'props': props}, sort_keys=True)
        with self.lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(self.path, 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
                lines = self._lines()
                if len(lines) > KEEP:
                    self._write(lines[-KEEP:])
            except OSError:
                pass                    # nowhere to write it: it is not written down

    def first(self, n=BATCH):
        """The oldest that wait, at most n."""
        with self.lock:
            out = []
            for line in self._lines()[:n]:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
            return out, min(n, len(self._lines()))

    def drop(self, n):
        """The oldest n reached the relay."""
        with self.lock:
            self._write(self._lines()[n:])

    def clear(self):
        with self.lock:
            self._write([])

    def _lines(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                return [x for x in f.read().splitlines() if x.strip()]
        except OSError:
            return []

    def _write(self, lines):
        try:
            if not lines:
                os.remove(self.path)
                return
            tmp = self.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(''.join(x + '\n' for x in lines))
            os.replace(tmp, self.path)
        except OSError:
            pass
