"""The language its owner reads the app in.

Every word the app shows is written in Chinese where it is used, and that sentence is also its key: words/en.json says
it in English. Another language is another file beside it. A part that changes within a sentence is a {name} in it,
so that each language says the whole sentence its own way:

    t('{who} 问了你一个问题', who=name)

Which language: the one its owner chose (kept on their account at the relay, for every computer and browser), else
the one of the window that asks (a browser's Accept-Language: Chinese if that is its first language, else English).
The core whose work this thread does says it (`within`); a thread of none, and a sentence without a key in the
file, is said in Chinese."""
import json
import os
import re
import threading
import time

LANGS = ('zh', 'en')
NAMES = {'zh': '中文', 'en': 'English'}        # zh-only: each language's own name, as its readers write it
HOME = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'words')
_here = threading.local()
_tables = {}


def table(code):
    """{Chinese: this language} (empty for Chinese, and for a language without a file)."""
    if code not in _tables:
        words = {}
        # en.json, and the parts of it kept apart while they are being written (en-*.json)
        for name in sorted(os.listdir(HOME)) if os.path.isdir(HOME) else []:
            if name == code + '.json' or name.startswith(code + '-') and name.endswith('.json'):
                try:
                    with open(os.path.join(HOME, name), encoding='utf-8') as f:
                        words.update((k, v) for k, v in json.load(f).items() if isinstance(v, str) and v)
                except (OSError, ValueError):
                    pass
        _tables[code] = words
    return _tables[code]


def pick(heard):
    """A browser's Accept-Language ('zh-CN,zh;q=0.9,en;q=0.8') -> 'zh' or 'en'; nothing heard -> ''."""
    first = (heard or '').split(',')[0].split(';')[0].strip().lower()
    return '' if not first or first == '*' else 'zh' if first.startswith('zh') else 'en'


def known(code):
    return code if code in LANGS else ''


def within(app):
    """This thread does the work of this core from now on: its words are in that core's owner's language."""
    _here.app = app


def now():
    app = getattr(_here, 'app', None)
    return (app.lang() if app is not None else '') or 'zh'


def put(text, kw):
    return re.sub(r'\{(\w+)\}', lambda m: str(kw[m.group(1)]) if m.group(1) in kw else m.group(0), text) if kw else text


def t(text, code=None, /, **kw):
    """`text` (Chinese) in the language of now, or of `code`, its {name}s filled in. What follows ## is never shown:
    one Chinese sentence said two ways in another language is two keys ('同事##左栏分组'), and a part only another
    language says is named there ('本人确认##{who}': Confirmed by {who}). Another language may leave a part out."""
    code = code or now()
    return put((code != 'zh' and table(code).get(text)) or text.split('##')[0], kw)


MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def day(t, code=None):
    """A day as said in the language of now: 12-19, Dec 19."""
    lt = time.localtime(t)
    return time.strftime('%m-%d', lt) if (code or now()) == 'zh' else '%s %d' % (MONTHS[lt.tm_mon - 1], lt.tm_mday)


def N_(text):
    """Marks a sentence said later, through t, where it is shown (a table made when the module is loaded)."""
    return text


def page(html):
    """The app's page with the words of every language in it (the page has `var WORDS = {};` for them). Written into
    the page itself: in a browser the page may run only its own script."""
    words = json.dumps({c: table(c) for c in LANGS if c != 'zh'}, ensure_ascii=False, separators=(',', ':'))
    words = words.replace('</', '<\\/').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    return html.replace('var WORDS = {};', 'var WORDS = %s;' % words, 1)
