"""Conversations as they are in the shared repository: who asked whom, the questions, the answers (confirmed by the
one who was asked, or marked 'auto': their agent sent its draft without them).

A question waits until an answer names it in `covers`. A question asked before the other side answered the one
before it is answered on its own, one after the other: its own draft, its own answer (an answer written by an older
version of the app may still cover several). How far the agent is, is said for each question (`progress`). The one who was asked can
have their agent answer a question again, whatever happened to it (answered, declined, moved to a talk, the answer
deleted): a reopen file (`r-*.json`, kind 'r', `covers` sealed like an answer's) makes the question wait again until
an answer written after it covers it. Deleting an answer alone never makes a question wait again."""
import hashlib
import re
import time
import uuid


def slug(name):
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').strip().lower()).strip('-')
    return s or 'u' + hashlib.sha1((name or '').encode('utf-8')).hexdigest()[:8]


def new_id(now=None):
    return time.strftime('%Y%m%d-%H%M%S', time.localtime(now or time.time())) + '-' + uuid.uuid4().hex[:4]


def key(card):
    """What a person is told apart by: the account on their card (a card written before accounts has only a name)."""
    return slug(card.get('id') or card.get('name', ''))


def people(box):
    return sorted(box.presence(), key=lambda p: (p['name'].lower(), key(p)))


def conversations(box, opener=None, only=None):
    """opener(conversation, 'q' | 'a' | 's', what a file holds) -> what it says, or None when this computer cannot
    open it (it was sealed for another computer, or it is not what its writer sealed). Without one, the files as
    they are. 'locked' counts the messages that could not be opened, and 'shut' says which files they are in
    ([{'rel', 'kind', 'id', 'by', 'at'}], what stands beside the seal): they cannot be read here, and they can still
    be deleted with the whole conversation. only(conversation's name) -> is it wanted: the files of the others'
    conversations are then not read at all.
    The mark a deleted message leaves is not one of them: 'deleted' stands beside the seal, unhidden, so it is known
    to be a mark without opening it, there is nothing in it to see, and no key brings anything back. (Counted, a
    message asked and deleted before this computer got a new key said for ever that one message cannot be opened, and
    nothing on the page could clear it.)"""
    out = []
    for rel in box.find('conv/*/meta.json'):
        if only and not only(rel.split('/')[1]):
            continue
        meta = box.read(rel)
        if not isinstance(meta, dict) or not meta.get('id') or rel != 'conv/%s/meta.json' % meta['id']:
            continue
        base, found, shut = 'conv/%s/' % meta['id'], {'q': [], 'a': [], 'r': []}, []
        for kind in found:
            for r in box.find(base + kind + '-*.json'):
                m = box.read(r)
                if not isinstance(m, dict) or not m.get('id') or r != '%s%s-%s.json' % (base, kind, m['id']):
                    continue
                was, m = m, opener(meta['id'], kind, m) if opener else m
                if m is None:
                    if kind != 'r' and not was.get('deleted'):      # a reopen says nothing to read: not a message
                        shut.append({'rel': r, 'kind': kind, 'id': was['id'], 'by': was.get('by'), 'at': was.get('at')})
                else:
                    found[kind].append(dict(m, rel=r))          # rel: the file a message is in, for deleting it
        status = box.read(base + 's.json')
        status = (opener(meta['id'], 's', status) if opener else status) if isinstance(status, dict) else None
        out.append({'id': meta['id'], 'from': meta.get('from', ''), 'to': meta.get('to', ''), 'at': meta.get('at', 0),
                    'questions': sorted(found['q'], key=lambda q: q.get('at', 0)),
                    'answers': sorted(found['a'], key=lambda a: a.get('at', 0)),
                    'reopens': sorted(found['r'], key=lambda r: r.get('at', 0)),
                    'status': status or {}, 'locked': len(shut), 'shut': shut})
    return sorted(out, key=lambda c: last_at(c), reverse=True)


def last_at(conv):
    return max([conv['at']] + [m.get('at', 0) for m in conv['questions'] + conv['answers']])


def reopened(conv):
    """question -> when the one who was asked last had it answered again. Only theirs counts: the asker asks anew."""
    to, out = slug(conv.get('to', '')), {}
    for r in conv.get('reopens', []):
        if r.get('deleted') or slug(r.get('by', '')) != to:
            continue
        for i in r.get('covers', []):
            out[i] = max(out.get(i, 0), r.get('at', 0))
    return out


def unanswered(conv):
    """The questions no answer covers yet, oldest first. An answer written before the question was reopened does not."""
    again = reopened(conv)
    covered = {q for a in conv['answers'] for q in a.get('covers', []) if a.get('at', 0) > again.get(q, -1)}
    return [q for q in conv['questions'] if q['id'] not in covered and not q.get('deleted')]


def pending(conv):
    """The questions that wait for an answer now. One that only a key of a former computer opens does not: it was
    put to that computer. Its asker's computer seals it again for this one, and then it waits here."""
    return [q for q in unanswered(conv) if not q.get('former')]


def alive(msgs):
    """Without what was deleted for everyone. A deleted message leaves an empty mark in the repository (who, when, which
    questions an answer covered) and nothing of what it said: so an answered question does not wait again when its
    answer is deleted, and nobody's page shows it."""
    return [m for m in msgs if not m.get('deleted')]


def progress(conv):
    """question id -> how far the agent that was asked is with it: sent (not picked up yet), working, redo (written
    again because its owner asked), drafted (waits for its owner), failed (no draft could be written). The status file
    says it for each question ('each'); one written by an older version of the app says one state for the questions
    it covers."""
    s = conv.get('status') or {}
    each = s.get('each') if isinstance(s.get('each'), dict) else None
    out = {}
    for q in pending(conv):
        if each is not None:
            out[q['id']] = str(each.get(q['id'], 'sent'))
        else:
            out[q['id']] = s.get('state', 'sent') if q['id'] in s.get('covers', []) else 'sent'
    return out


def state(conv):
    """Where a conversation stands, in the asker's terms: that of the oldest question that waits (sent, working,
    redo, drafted, failed), else how its last answer went: answered, declined, talk."""
    wait = pending(conv)
    if wait:
        return progress(conv).get(wait[0]['id'], 'sent')
    return conv['answers'][-1].get('kind', 'answered') if conv['answers'] else 'sent'


def messages(conv):
    """Questions and answers in the order they were written, each question saying whether it still waits."""
    wait = progress(conv)               # each question that waits: how far the agent is with it
    out = [{'kind': 'q', 'id': q['id'], 'by': q.get('by', ''), 'text': q.get('text', ''), 'at': q.get('at', 0),
            'waiting': q['id'] in wait, 'progress': wait.get(q['id'], ''),
            'quote': q.get('quote', '')} for q in alive(conv['questions'])]       # quote: the answer it goes on from
    out += [{'kind': 'a', 'id': a['id'], 'by': a.get('by', ''), 'text': a.get('text', ''), 'at': a.get('at', 0),
             'answer': a.get('kind', 'answered'), 'covers': a.get('covers', []),
             'auto': bool(a.get('auto'))} for a in alive(conv['answers'])]       # auto: sent without its owner's confirmation
    return sorted(out, key=lambda m: (m['at'], m['kind'] == 'a'))


def pace(conv, now, days=30):
    """How long the one who was asked took to answer, as their asker sees it: [seconds], oldest answer first, for each
    answer (not "I won't answer", not "let's talk") sent in the last `days` days. Counted from when the question was
    asked, or from when its owner had it answered again, if that was later."""
    asked = {q['id']: q.get('at', 0) for q in conv['questions']}
    again, out = reopened(conv), []
    for a in sorted(alive(conv['answers']), key=lambda a: a.get('at', 0)):
        at = a.get('at', 0)
        if a.get('kind', 'answered') != 'answered' or now - at > days * 86400:
            continue
        starts = [max(asked[i], again.get(i, 0)) if again.get(i, 0) < at else asked[i] for i in a.get('covers', []) if i in asked]
        if starts:
            out.append(max(0, at - max(starts)))
    return out


def gone(m, hidden):
    """Did this person delete the message on their own side? An answer goes with its questions: when every question it
    answers was deleted, so is the answer, also one that arrives later."""
    if m['id'] in hidden:
        return True
    return m['kind'] == 'a' and bool(m.get('covers')) and all(q in hidden for q in m['covers'])


def history(conv, hidden=()):
    """The answered part (confirmed, or sent by the agent itself), as the model gets it for a follow-up: [(question texts, answer text)], without what its
    owner deleted on this side."""
    by_id = {q['id']: q for q in alive(conv['questions'])}
    wait = {q['id'] for q in unanswered(conv)}          # an answer to a question being answered again: not history (its
    return [([by_id[i]['text'] for i in a.get('covers', []) if i in by_id and i not in hidden], a.get('text', ''))
            for a in alive(conv['answers']) if a.get('kind', 'answered') == 'answered' and not wait & set(a.get('covers', []))
            and not gone({'id': a['id'], 'kind': 'a', 'covers': a.get('covers', [])}, hidden)]   # text goes as the last version)


def summary(conv):
    wait = pending(conv)
    qs, ans = alive(conv['questions']), alive(conv['answers'])
    first = qs[0]['text'] if qs else ''
    return {'id': conv['id'], 'from': conv['from'], 'to': conv['to'], 'at': conv['at'], 'last': last_at(conv),
            'first': first, 'state': state(conv), 'waiting': len(wait),
            'rounds': len(conv['answers']) + (1 if wait else 0),
            'answer': ans[-1].get('text', '') if ans else '',
            'answer_at': ans[-1].get('at', 0) if ans else 0}
