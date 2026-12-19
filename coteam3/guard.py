"""Who is in the team, as its relay says it.

Who is in a team, who its admins are, which computer a person uses now and what the team's rules are, is said by the
relay the team uses (relay/server.py): a person is let in by a code sent to their mail address, and an admin is a role
on that account. This computer takes the list from there (take_roster) and keeps the one it took last, so that it
still knows its team when the relay cannot be reached.

Nothing is sealed here. What two people write to each other is kept by the relay, encrypted where it is kept, and
given to those two only; the relay says who wrote each file. So a person who logs in on another computer finds their
conversations there, and this computer holds no key that could be lost.

One account works on one computer at a time: the one that logged in last. That is all `standing` says."""
import json
import os
import re
import time

PAIR = re.compile(r'^p-([a-z0-9]+(?:-[a-z0-9]+)*)--([a-z0-9]+(?:-[a-z0-9]+)*)$')


def slug(name):
    from . import talk
    return talk.slug(name)


class Guard:
    def __init__(self, folder, machine):
        self.folder, self.machine = folder, machine        # machine: what tells this computer from its owner's others
        self.last = self._load('roster.json')               # the list this computer last took from the relay
        self._members = self._parse(self.last)

    # ---- files of this computer ----
    def _load(self, name):
        try:
            with open(os.path.join(self.folder, name), encoding='utf-8') as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, name, value):
        path = os.path.join(self.folder, name)
        fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, indent=1)
        os.replace(path + '.tmp', path)

    # ---- the team's list ----
    @staticmethod
    def _parse(doc):
        got = doc.get('members') if isinstance(doc, dict) else None
        return {who: m for who, m in got.items() if isinstance(m, dict) and m.get('id')} if isinstance(got, dict) else {}

    def take_roster(self, view):
        """Take the team as the relay has it now (what relaybox.RelayBox.roster answers). -> did anything change."""
        members = {}
        for m in view.get('members') or []:
            if isinstance(m, dict) and isinstance(m.get('email'), str):
                # id: the account's user id, what files are named by and say who wrote them (a relay from before user
                # ids said the address); email: how they log in, shown to the team
                members[m.get('slug') or slug(m['email'])] = {
                    'id': m.get('id') or m['email'], 'email': m['email'], 'name': m.get('name') or '', 'role': m.get('role') or 'member',
                    'joined': m.get('joined') or 0, 'device': m.get('device') or '', 'at': int(m.get('device_at') or 0)}
        doc = {'team': view.get('id', ''), 'name': view.get('name', ''), 'rev': view.get('rev', 0), 'members': members,
               'rules': view.get('rules') or {}, 'invites': view.get('invites') or [],
               # what the team pays for: 'free' or 'paid'; how many people it may have (None: any number); how many
               # places are taken (who is in, and who was invited and is not in yet)
               'plan': view.get('plan') or '', 'seats': view.get('seats'), 'used': view.get('used')}
        if doc == self.last:
            return False
        self.last, self._members = doc, members
        self._save('roster.json', doc)
        return True

    def forget_roster(self):
        """Logged out, or taken out of the team."""
        self.last, self._members = {}, {}
        self._save('roster.json', {})

    def version(self):
        return self.last.get('rev', 0)

    def members(self):
        """{who: {'id', 'name', 'role', 'joined', 'device', 'at'}}: everyone in the team, logged in on a computer or not yet."""
        return self._members

    everyone = members

    def admins(self):
        return {who for who, m in self._members.items() if m.get('role') == 'admin'}

    def rules(self):
        return self.last.get('rules') or {}

    def standing(self, who):
        """'in': the list names this computer for the account. 'other': it names another one, or none yet. 'out': the
        account is not in the team."""
        m = self._members.get(who)
        if not m:
            return 'out'
        return 'in' if m.get('device') == self.machine else 'other'

    # ---- what is written for the others ----
    @staticmethod
    def card(fields):
        return dict(fields)

    def open_card(self, doc):
        """The card when it is one of a member of the team, else None. (Whose it is, the relay has checked.)"""
        return doc if isinstance(doc, dict) and slug(str(doc.get('id', ''))) in self._members else None

    def seal(self, conv, kind, other, plain, secret):
        """One file of a conversation with `other`: what stands in it, as it is written. None when the other person
        is not in the team. (The name is from when it was sealed between two computers; the relay keeps it encrypted.)"""
        return dict(plain, **secret) if other in self._members else None

    @staticmethod
    def open(conv, kind, other, doc):
        """-> (the file, '') or (None, 'broken')"""
        return (doc, '') if isinstance(doc, dict) else (None, 'broken')

    # ---- what the team shares ----
    @staticmethod
    def seal_team(me, value):
        return {'by': me, 'at': int(time.time()), 'value': value}

    def open_team(self, me, doc):
        """What an admin put there for the team, or None. (Only an admin may write that file: the relay sees to it.)"""
        if not isinstance(doc, dict) or doc.get('by') not in self.admins() or not isinstance(doc.get('value'), dict):
            return None
        return doc['value']

    @staticmethod
    def team_covers(doc):
        return isinstance(doc, dict) and isinstance(doc.get('value'), dict)


def pair(conv):
    """('asker', 'asked') of a conversation, from its name: p-<asker>--<asked>. None for any other name."""
    m = PAIR.match(conv or '')
    return (m.group(1), m.group(2)) if m else None
