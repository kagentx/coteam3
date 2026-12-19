"""What must not lie in a file on this computer (the login at the relay, a Notion token its owner typed) is kept in
the macOS keychain: there it is encrypted with its owner's login password, and it is not in a copy somebody makes of
the data folder, nor in a backup of it.

One keychain item holds all of them. It is written and read with /usr/bin/security, which every Mac has; what is
written goes to it on its standard input, never on its command line, where other programs could see it.

    v = Vault('Co Team 3')
    v.read()            -> {'token': '...'}, {} when nothing is kept yet, None when the keychain cannot be used
    v.write({...})      -> True when it is kept ({} takes the item away)

A reader of this should know what it does not do: another program its owner runs can ask /usr/bin/security for the
item as well. It protects what is at rest, not against a program that already runs as its owner."""
import base64
import json
import os
import subprocess
import sys

SECURITY = '/usr/bin/security'
ACCOUNT = 'login'
NOT_THERE = 44          # what `security` ends with when there is no such item


class Vault:
    def __init__(self, service, run=None):
        self.service = ''.join(c for c in service if c not in '"\\\n\r')         # it is written inside quotes
        self._run = run or self._security

    @staticmethod
    def usable():
        import os
        return sys.platform == 'darwin' and os.access(SECURITY, os.X_OK)

    def _security(self, args, said=None):
        """-> (how it ended, what it printed). `said`: lines for its interactive mode, so nothing secret is an argument."""
        try:
            r = subprocess.run([SECURITY] + args, input=said, capture_output=True, text=True, timeout=20)
            return r.returncode, r.stdout
        except (OSError, subprocess.SubprocessError):
            return -1, ''

    def read(self):
        code, out = self._run(['find-generic-password', '-s', self.service, '-a', ACCOUNT, '-w'])
        if code == NOT_THERE:
            return {}
        if code != 0:
            return None
        try:
            kept = json.loads(base64.b64decode(out.strip()).decode('utf-8'))
            return kept if isinstance(kept, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}           # an item that is not ours to read: written over the next time

    def write(self, secrets):
        if not secrets:
            code, _ = self._run(['delete-generic-password', '-s', self.service, '-a', ACCOUNT])
            return code in (0, NOT_THERE)
        value = base64.b64encode(json.dumps(secrets, sort_keys=True).encode('utf-8')).decode('ascii')      # no spaces, no quotes
        code, _ = self._run(['-i'], 'add-generic-password -U -s "%s" -a %s -l "%s" -w %s\n' % (self.service, ACCOUNT, self.service, value))
        return code == 0 and self.read() == secrets


class Doc:
    """One small JSON document that holds something secret: what the team shares (team.json: its Notion token, its
    Google client), the owner's Google connections (google.json), the Google client its admin chose
    (google-client.json). On the Mac, with the data folder everybody has (`service` named), each is an item of its own
    in the keychain: the app and the reader beside the assistant both write some of them, and one item each means
    neither ever writes over what the other wrote, nor over the login. A file left from before is moved in the first
    time it is read. Without a service (a folder somebody named for a trial, or not a Mac): the file, as before.

        Doc(folder, 'google.json', 'Co Team 3').read() -> {...}, {} when there is nothing
        Doc(...).write({...})                            ({} takes it away)"""
    def __init__(self, folder, name, service=None, vault=None):
        self.path = os.path.join(folder, name)
        self.vault = vault or (Vault('%s · %s' % (service, name)) if service and Vault.usable() else None)

    def _file(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return None

    def _drop_file(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def read(self):
        if self.vault is not None:
            kept, left = self.vault.read(), self._file()
            if kept is not None:
                if left is None:
                    return kept
                if not left or self.vault.write(left):          # from before: in the keychain from now on
                    self._drop_file()
                    return left or kept
        return self._file() or {}

    def write(self, value):
        value = value if isinstance(value, dict) else {}
        if self.vault is not None and self.vault.write(value):
            self._drop_file()
            return
        if not value:
            self._drop_file()
            return
        fd = os.open(self.path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, indent=1)
        os.replace(self.path + '.tmp', self.path)
