"""Co Team 3: ask a teammate's agent. It looks through that teammate's own computer, drafts an answer, and the
answer leaves their computer only after they confirm it, unless they switched that off for drafts the agent is sure of."""
# what people are told: the first one given out is 0.0.1 (before it, 0.1.x and 0.2.0 were only tried here).
# Alone on its line: desktop-app/scripts/check.sh reads it
__version__ = '0.0.2'
# Which of two programs of Co Team 3 is the newer one: it only goes up, whatever __version__ says. On one computer the
# Mac app keeps the small agent program at its own build (run.py keep_agent), never at an older one
__build__ = 2026121616
# What the relay is told this program understands (relay/server.py): people named by user id, files sealed by the relay.
# Apps from before it was said (0.1.x, 0.2.0) are told apart by their version, which is how a relay knew them then
PROTOCOL = 2
