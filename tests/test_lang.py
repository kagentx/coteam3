"""The English interface: every sentence a person is shown goes through the words
of their language, each has its English, and the language is the one they chose, else their window's."""
import ast
import json
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'relay'))

from coteam3 import lang  # noqa: E402

HAN = re.compile(r'[㐀-鿿！-～、-】—…]')
CJK = re.compile(r'[㐀-鿿]')
HOLE = re.compile(r'\{(\w+)\}')
MARK = 'zh-only'            # a line that holds Chinese no person is shown (said to the agent, or read in what it wrote)

PY = sorted([os.path.join('coteam3', f) for f in os.listdir(os.path.join(ROOT, 'coteam3')) if f.endswith('.py')] + ['relay/web.py'])
PAGES = ['coteam3/static/index.html', 'coteam3/static/quick.html']
SHELL = [os.path.join('desktop-app', 'src', f) for f in sorted(os.listdir(os.path.join(ROOT, 'desktop-app', 'src')))
         if f.endswith('.js') and f != 'words.js']


def read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


def marked(lines):
    """The numbers (from 1) of the lines that hold Chinese on purpose: those with the mark, and those between
    a line with 'zh-only{' and one with '}zh-only'."""
    out, block = set(), False
    for n, line in enumerate(lines, 1):
        if MARK + '{' in line:
            block = True
        if block or MARK in line:
            out.add(n)
        if '}' + MARK in line:
            block = False
    return out


def py_strings(rel):
    """-> [(line, text, said)]: each string with Chinese in it, and whether it is what t / N_ is given to say."""
    src = read(rel)
    tree, ok = ast.parse(src), marked(src.splitlines())
    said, docs = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            f = node.func
            if (f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else '') in ('t', 'N_'):
                said.add(id(node.args[0]))
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and CJK.search(node.value) and id(node) not in docs:
            if not set(range(node.lineno, (node.end_lineno or node.lineno) + 1)) & ok:
                out.append((node.lineno, node.value, id(node) in said))
            elif id(node) in said:
                out.append((node.lineno, node.value, True))
    return out


def js_strings(src):
    """-> [(line, text, said)] for the strings in a script: whether each is what tr / t / N_ is given to say.
    Comments and regular expressions are passed over (a / starts one where a value may begin)."""
    out, i, n, line, last = [], 0, len(src), 1, ''
    while i < n:
        c = src[i]
        if c == '\n':
            line += 1
        if src.startswith('//', i):
            j = src.find('\n', i)
            i = n if j < 0 else j
            continue
        if src.startswith('/*', i):
            j = src.find('*/', i + 2)
            line += src.count('\n', i, j)
            i = j + 2
            continue
        if c == '/' and (last == '' or last in '(,=:[!&|?{};+-*%<>~^' or src[max(0, i - 7):i].rstrip().endswith('return')):
            j, cls = i + 1, False
            while j < n and (src[j] != '/' or cls):
                if src[j] == '\\':
                    j += 1
                elif src[j] == '[':
                    cls = True
                elif src[j] == ']':
                    cls = False
                elif src[j] == '\n':
                    break
                j += 1
            i, last = j + 1, 'x'
            continue
        if c in '\'"`':
            j, text = i + 1, []
            while j < n and src[j] != c:
                if src[j] == '\\':
                    nxt = src[j + 1]
                    text.append({'n': '\n', 't': '\t'}.get(nxt, nxt))
                    j += 2
                    continue
                text.append(src[j])
                j += 1
            s = ''.join(text)
            if CJK.search(s):
                before = src[max(0, i - 8):i].rstrip()
                out.append((line, s, bool(re.search(r'(?<![\w.])(tr|t|N_)\($', before))))
            line += src.count('\n', i, j)
            i, last = j + 1, 'x'
            continue
        if not c.isspace():
            last = c if not (c.isalnum() or c in '_$') else 'x'
        i += 1
    return out


def scripts(rel):
    """The scripts of a page, each with the line it starts at."""
    src = read(rel)
    for m in re.finditer(r'<script[^>]*>(.*?)</script>', src, re.S):
        yield src.count('\n', 0, m.start(1)), m.group(1)


def js_file(rel, page=False):
    src, out = read(rel), []
    ok = marked(src.splitlines())
    parts = scripts(rel) if page else [(0, src)]
    for start, body in parts:
        for n, s, said in js_strings(body):
            if said or start + n not in ok:
                out.append((start + n, s, said))
    if page:            # the words outside the script: the page's title and what it shows before the script ran
        body = re.sub(r'<script.*?</script>|<style.*?</style>|<!--.*?-->', '', src, flags=re.S)
        for m in re.finditer(r'>([^<]*)<', body):
            if CJK.search(m.group(1)):
                n = src.count('\n', 0, src.find(m.group(0))) + 1
                if n not in ok:
                    out.append((n, m.group(1).strip(), False))
    return out


class EverySentence(unittest.TestCase):
    def all_said(self):
        found = {}
        for rel in PY:
            for n, s, said in py_strings(rel):
                found.setdefault(rel, []).append((n, s, said))
        for rel in PAGES:
            found[rel] = js_file(rel, page=True)
        return found

    def test_what_a_person_is_shown_goes_through_their_language(self):
        bare = ['%s:%d  %s' % (rel, n, s[:60]) for rel, got in self.all_said().items() for n, s, said in got if not said]
        self.assertEqual(bare, [], '\nChinese shown without tr / t / N_ (or the zh-only mark):\n' + '\n'.join(bare))

    def test_each_has_its_english_with_the_same_holes(self):
        en = lang.table('en')
        keys = {s for got in self.all_said().values() for _, s, said in got if said}
        missing = sorted(k for k in keys if k not in en)
        self.assertEqual(missing, [], '\nNo English in coteam3/words/en.json for:\n' + '\n'.join(missing))
        # English may leave a part out (Don't answer), never say one the Chinese does not name (also after ##)
        holes = sorted(k for k in keys if k in en and set(HOLE.findall(en[k])) - set(HOLE.findall(k)))
        self.assertEqual(holes, [], '\nThe English says {names} the Chinese does not:\n' + '\n'.join('%s  ->  %s' % (k, en[k]) for k in holes))
        unused = sorted(set(en) - keys)
        self.assertEqual(unused, [], '\nIn en.json but said nowhere:\n' + '\n'.join(unused))

    def test_no_english_is_left_in_chinese(self):
        en = lang.table('en')
        self.assertEqual(sorted(k for k, v in en.items() if CJK.search(v)), [])

    def test_the_shell_says_its_own_words_in_both(self):
        words = read('desktop-app/src/words.js')
        table = {k: v for k, _, v in re.findall(r"^\s*'([^']+)': (['\"])(.*)\2,?$", words, re.M)}
        bare, missing = [], []
        for rel in SHELL:
            for n, s, said in js_file(rel):
                if not said:
                    bare.append('%s:%d  %s' % (rel, n, s))
                elif s not in table:
                    missing.append(s)
                elif set(HOLE.findall(s)) - set(HOLE.findall(table[s])):
                    missing.append(s + ' (its {names})')
        self.assertEqual(bare, [])
        self.assertEqual(missing, [])


class Which(unittest.TestCase):
    def test_a_window_reads_chinese_when_that_is_its_first_language(self):
        for heard, code in [('zh-CN,zh;q=0.9,en;q=0.8', 'zh'), ('zh-TW', 'zh'), ('zh-Hans-CN', 'zh'), ('en-US,en;q=0.9,zh-CN;q=0.8', 'en'),
                            ('fr-FR', 'en'), ('ja', 'en'), ('', ''), ('*', '')]:
            self.assertEqual(lang.pick(heard), code, heard)

    def test_a_sentence_is_said_whole_in_english_with_its_parts(self):
        lang._tables['en'] = dict(lang.table('en'), **{'{who} 问了你一个问题（测试）': '{who} asked you a question (test)'})
        try:
            self.assertEqual(lang.t('{who} 问了你一个问题（测试）', 'en', who='Iris'), 'Iris asked you a question (test)')
            self.assertEqual(lang.t('{who} 问了你一个问题（测试）', 'zh', who='林夏'), '林夏 问了你一个问题（测试）')
            self.assertEqual(lang.t('没有的句子', 'en'), '没有的句子')         # no English for it: in Chinese
        finally:
            lang._tables.pop('en', None)

    def test_the_page_carries_the_words_and_nothing_can_close_its_script(self):
        lang._tables['en'] = {'关</script>': 'x</script><b>'}
        try:
            html = lang.page('<script>var WORDS = {};</script>')
            self.assertNotIn('x</script>', html)
            self.assertEqual(json.loads(html[len('<script>var WORDS = '):-len(';</script>')].replace('<\\/', '</')), {'en': {'关</script>': 'x</script><b>'}})
        finally:
            lang._tables.pop('en', None)


import test_flow  # noqa: E402


class Kept(test_flow.Fixture):
    """Chosen once, on the account: every computer and browser of theirs follows."""

    def test_until_chosen_it_is_the_windows_and_chosen_it_is_everywhere(self):
        alex = self.person(test_flow.ALEX)
        self.assertEqual(alex.handle('GET', 'state', {}, None, 'en-US,en;q=0.9')[1]['lang'], 'en')
        self.assertEqual(alex.handle('GET', 'state', {}, None, 'zh-CN,zh;q=0.9')[1]['lang'], 'zh')
        self.assertEqual(alex.handle('GET', 'state', {}, None)[1]['lang'], 'zh')          # no window: the one that asked last
        self.assertEqual(alex.handle('GET', 'badge', {}, None)[1]['lang'], 'zh')
        self.assertEqual(self.relay.me(test_flow.ALEX)['lang'], '')

        self.assertEqual(alex.handle('POST', 'lang', {}, {'lang': 'en'}, 'zh-CN'), (200, {'ok': True, 'lang': 'en'}))
        self.assertEqual(self.relay.me(test_flow.ALEX)['lang'], 'en')
        d = alex.handle('GET', 'state', {}, None, 'zh-CN')[1]
        self.assertEqual((d['lang'], d['lang_chosen']), ('en', 'en'))       # chosen: not the window's any more
        self.assertEqual(alex.handle('POST', 'name', {}, {'name': ''}, 'zh-CN')[1]['error'][:4], 'Name')
        self.assertEqual(alex.handle('POST', 'lang', {}, {'lang': 'fr'})[0], 400)

        other = self.person(test_flow.ALEX, at='-mini')            # another Mac of theirs: it logs in in English
        self.assertEqual(other.handle('GET', 'state', {}, None, 'zh-CN')[1]['lang'], 'en')

    def test_chosen_on_another_computer_this_one_learns_it(self):
        alex = self.person(test_flow.ALEX)
        alex.handle('GET', 'state', {}, None, 'zh-CN')
        self.relay.set_lang(test_flow.ALEX, 'en')
        alex._usage_at = 0
        alex._send_usage(1e10)              # what it asks the relay now and then
        self.assertEqual(alex.handle('GET', 'badge', {}, None)[1]['lang'], 'en')

    def test_another_person_on_this_computer_does_not_get_the_language_of_the_one_before(self):
        alex = self.person(test_flow.ALEX)
        alex.handle('POST', 'lang', {}, {'lang': 'en'})
        alex.logout({})
        self.login(alex, test_flow.MIA)
        self.assertEqual(alex.handle('GET', 'state', {}, None, 'zh-CN')[1]['lang'], 'zh')


if __name__ == '__main__':
    unittest.main()
