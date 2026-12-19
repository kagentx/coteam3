"""The tool server (MCP over stdin and stdout), started by the assistant for one question.

    python -m coteam3.reader_server --folder <this program's folder> [--home <home>] [--log <file>] [--only a,b]

It offers the read-only tools of tools.Reader and nothing else. Each call is written to the log, so the owner sees
what the agent looked up, whichever assistant ran it."""
import argparse
import json
import sys
import time

from .tools import Reader


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--folder', required=True)
    ap.add_argument('--home', default=None)
    ap.add_argument('--state-root', default=None)
    ap.add_argument('--log', default='')
    ap.add_argument('--every', action='store_true', help='all that can be read, whatever the switches (its owner\'s own drafts)')
    ap.add_argument('--only', default=None, help='comma-separated tool names: offer these alone')
    ap.add_argument('--vault', default=None, help='the name the keychain items of secrets go by (keychain.Doc)')
    a = ap.parse_args(argv)
    only = [n.strip() for n in a.only.split(',') if n.strip()] if a.only is not None else None
    reader = Reader(a.folder, a.home, a.state_root, every=a.every, only=only, vault=a.vault)

    def send(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + '\n')
        sys.stdout.flush()

    def note(tool, args, text, failed):
        if a.log:
            try:
                with open(a.log, 'a', encoding='utf-8') as f:
                    f.write(json.dumps({'tool': tool, 'what': json.dumps(args, ensure_ascii=False)[:200], 'chars': len(text),
                                        'failed': failed, 'at': time.time()}, ensure_ascii=False) + '\n')
            except OSError:
                pass

    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        i, method, params = m.get('id'), m.get('method'), m.get('params') or {}
        if method == 'initialize':
            send({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': params.get('protocolVersion', '2024-11-05'),
                                                       'capabilities': {'tools': {}},
                                                       'serverInfo': {'name': 'agent-team-reader', 'version': '1'}}})
        elif method == 'tools/list':
            send({'jsonrpc': '2.0', 'id': i, 'result': {'tools': reader.tools()}})
        elif method == 'tools/call':
            name, args = params.get('name', ''), params.get('arguments') or {}
            try:
                text, failed = reader.call(name, args), False
            except Exception as e:           # the assistant gets the reason and can try something else
                text, failed = '没有查成：%s' % str(e)[:300], True      # zh-only: what the agent reads, in a process that knows no one's language
            note(name, args, text, failed)
            send({'jsonrpc': '2.0', 'id': i, 'result': {'content': [{'type': 'text', 'text': text}], 'isError': failed}})
        elif i is not None:
            send({'jsonrpc': '2.0', 'id': i, 'result': {}})


if __name__ == '__main__':
    main()
