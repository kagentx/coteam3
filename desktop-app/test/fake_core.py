#!/usr/bin/env python3
"""Stands in for run.py in the tests of the app's core.js: it is started the way the core is started and then
does one of the things a core can do, or do wrong. Which one, FAKE_CORE says:

    good       prints the line with the address, then stays
    noise      prints other lines first, then the line with the address, then stays
    flood      prints the address and then a megabyte more; ends with 0 only if every write went through
               (a pipe nobody reads would fill up and it would never end)
    leave      prints the address and ends by itself a moment later
    silent     prints nothing and stays
    closed     closes its output without having printed the address, and stays
    zero       prints an address whose port is 0
    big        prints an address whose port is no port (99999)
    args       prints what it was started with and in, as one line of JSON, then the address, then stays

Needs Python 3.9 or later and nothing else."""
import json
import os
import sys
import time

PORT = int(os.environ.get('FAKE_PORT') or 54321)


def say(text):
    print(text, flush=True)


def address(port=PORT):
    say('Co Team 3 is running: http://127.0.0.1:%s/' % port)


def stay():
    while True:
        time.sleep(1)


def main():
    how = os.environ.get('FAKE_CORE') or 'good'
    if how == 'good':
        address()
        stay()
    elif how == 'noise':
        say('getting ready')
        say('see http://localhost:1/ and https://127.0.0.1:2/ for nothing')
        address()
        stay()
    elif how == 'flood':
        address()
        line = 'x' * 1023
        for _ in range(1024):
            say(line)
        sys.exit(0)
    elif how == 'leave':
        address()
        time.sleep(0.3)
        sys.exit(0)
    elif how == 'silent':
        stay()
    elif how == 'closed':
        sys.stdout.flush()
        os.close(1)
        stay()
    elif how == 'zero':
        address(0)
        stay()
    elif how == 'big':
        address(99999)
        stay()
    elif how == 'args':
        say(json.dumps({'argv': sys.argv[1:], 'flags': [sys.flags.isolated, sys.flags.dont_write_bytecode],
                        'env': os.environ.get('PYTHONDONTWRITEBYTECODE'), 'kept': os.environ.get('COTEAM3_DATA')}))
        address()
        stay()
    else:
        sys.exit('fake_core.py: FAKE_CORE=%s is none of the ways it knows' % how)


if __name__ == '__main__':
    main()
