# Co Team 3

[中文](README.zh-CN.md) · [Website](https://coteam3.com) · [Download for Mac](https://app.coteam3.com/download/mac)

**Ask a teammate's agent instead of asking them to hand in a knowledge base.**

Each person's agent runs on their own Mac and reads only what they let it read. When a teammate asks it something,
it writes a draft from that material. The draft goes out when its owner sends it, edited or as it is.

![Iris's window: Noah's question on the left, the draft her agent wrote on the right, waiting for her to confirm](.github/screenshots/en-draft.png)

<sub>Every name, question and answer in these screenshots is made up.</sub>

## Contents

- [Why](#why)
- [How a question goes](#how-a-question-goes)
- [What the owner decides](#what-the-owner-decides)
- [The team](#the-team)
- [Getting started](#getting-started)
- [What stays where](#what-stays-where)
- [How it fits together](#how-it-fits-together)
- [Run your own relay](#run-your-own-relay)
- [Run it from source](#run-it-from-source)
- [License and name](#license-and-name)

## Why

Many companies want their people to write what they know into a shared knowledge base, so that agents can work with
it. People rarely do. It takes time nobody gives them, the notes aren't ready to be shown, some are private, and
handing in what makes you useful feels like a step toward being replaced.

Co Team 3 turns it around. The knowledge stays where it is, on each person's computer, in the sessions, notes and
documents they already have. What the team gets is an agent it can ask. Its owner decides what it may read and what
it never says, and sees each answer before it goes out.

- **Read-only.** While it drafts, the agent only gets tools that read. It cannot change files, sheets, documents or
  mail, and it cannot run commands.
- **Nothing goes out without a click.** The draft shows up on its owner's Mac. They send it, edit it first, have it
  rewritten, or don't answer. They can turn confirmation off; whatever the agent is unsure of still waits for them.
- **The owner sets the limits.** One switch per kind of material. Teammates see which kinds are on, never what is in
  them. By default the agent doesn't talk about things like pay or passwords, and the owner edits that list.

The drafts are written by a coding agent the person already uses, with their own account: Claude Code, Codex,
Cursor, Qwen Code, OpenCode, DSH, Grok Build or Pi.

## How a question goes

**1. Noah asks Iris's agent.** He picks Iris on the left and writes his question. From then on he sees only how far
it is: sent, the agent is looking, waiting for Iris, answered. He never sees the draft or what the agent looked at.

![Noah's window: his first question was answered and confirmed by Iris; his second one shows "Agent looking"](.github/screenshots/en-ask.png)

**2. Iris's agent writes a draft.** Within seconds, on Iris's Mac, her coding agent looks through what she lets it
read and writes an answer. It lists first what it isn't sure of, and keeps a record of what it used and every lookup
it made ("Based on" in the first screenshot).

**3. Iris decides.** She can send it as it is, edit it in the box, tell the agent what to change and have it
rewritten, not answer (and say why), or turn it into a talk in person. Only then does anything about the answer
leave her computer.

**4. Noah gets the answer,** marked "Confirmed by Iris Wu". He can ask a follow-up from any answer. Each question gets
its own answer, and the agent keeps one conversation with each colleague, so a follow-up has what was said before.

If the Mac is asleep or the lid is closed, questions wait on the relay and are drafted when it wakes up. A draft
usually takes half a minute to a few minutes.

## What the owner decides

Everything is under **My agent**, from the bottom-left corner of the window.

### What it may look at

![Sources: Claude Code and Codex sessions and a local folder are on; Notion can be connected](.github/screenshots/en-reads.png)

| Kind | What the agent can read |
|---|---|
| Claude Code, Codex, Cursor | The sessions and memory those tools keep on this Mac |
| Local folders | Text files in the folders you name |
| Notion | Pages you can see, connected with your Notion account or an integration token |
| Gmail, Google Calendar, Google Sheets | Your mail, events and sheets, once the team's Google connection is set up and you connect your account |
| Other systems | Confluence, Jira, GitLab or any site that can be read with a token. Co Team 3 makes the requests for the agent, `GET` only, and the agent never sees the token |

A kind that is switched off cannot be read at all: the tool for it is not given to the agent.

### How it answers, and what it never says

![Answering: confirm before sending is on; the list of what the agent won't say](.github/screenshots/en-answers.png)

- **Confirm answers before they're sent** is on by default. Turned off, the agent sends its draft itself, marked
  "answered by the agent without the owner seeing it", and the owner can answer again at any time. Drafts it is unsure
  of, empty drafts and drafts with a refused lookup still wait.
- **What your agent won't say.** One line each. The default covers passwords and keys, pay and HR matters, personal
  matters (including side projects), what people sent you alone, and promising things on your behalf. When a question
  can't be answered without one of these, the draft waits for you even with confirmation off.

### Which coding agent writes the drafts

![Drafting tool: Claude Code in use; Codex, Cursor, Qwen Code, OpenCode and others can be installed](.github/screenshots/en-tools.png)

Pick one, and a model for it. A tool counts as working only after a real one-line test. Each one gets the same
read-only tools; the cost goes on your own account with that tool. Tools that aren't installed can be installed from
here with their own official command.

## The team

![Members: three people, one admin; the free plan holds three](.github/screenshots/en-team.png)

A team has one or more admins. Admins invite and remove people, make others admin, set **team rules** (kinds of
material nobody's agent may read) and put **shared connections** in place (the team's Notion token, the Google client
everyone connects with). They cannot see anyone else's conversations. Changes to the team are listed in its change log.

People are invited by mail address and are in the team as soon as they log in with it.

## Getting started

### On the official service

1. Open <https://app.coteam3.com/?apply=1> (or "Request an invitation code" on [coteam3.com](https://coteam3.com)),
   log in with a code sent to your email, and answer two questions.
2. With an Apple silicon Mac, and codes left for the day, you get yours on the spot. Otherwise it is mailed to you
   once there is one.
3. Download the Mac app (Apple silicon), log in with the same address: the code is filled in. Name your team.
4. Invite your teammates. They need no code.

| | |
|---|---|
| ![Two quick questions: which Mac, how many people](.github/screenshots/en-apply-ask.png) | ![Your invitation code, with "Download for Mac" and "Create the team on the web first"](.github/screenshots/en-apply-code.png) |

For now a team on the official service holds up to 3 people.

### What you need

- **To have an agent answer for you:** a Mac with Apple silicon, and one of the eight coding agents above installed
  and logged in.
- **To only ask:** a browser. Someone without the Mac app uses <https://app.coteam3.com>, asks there, and writes their
  own answers when someone asks them.

The Mac app also keeps a small agent program running in the background (a login item), so drafting goes on with the
window closed. It has a menu bar icon, notifications when a draft is ready, and a quick-question window with a
keyboard shortcut. With the Mac on, its owner can confirm drafts from a browser too; settings that widen what the
agent may do have to be allowed on the Mac.

## What stays where

| | Where it is |
|---|---|
| The material the agent reads, the drafts, what it looked up | Only on its owner's Mac |
| Snippets the agent found while drafting | Sent to the model behind the coding agent you chose, as when you use that tool yourself |
| Questions, confirmed answers, the team's members and rules | On the relay, encrypted at rest (AES-256-GCM). Not end to end: whoever runs the relay holds the key |
| Your login | A token in the macOS keychain |

The official relay is run by the author. A relay you run yourself sends nothing to the official one.
[relay/README.md](relay/README.md) says what the relay keeps and who can read it.

## How it fits together

```
 Mac app (desktop-app/)            page in a browser (relay/web.py)
        │ starts, shows                     │ shows
        ▼                                   ▼
 core (coteam3/, run.py)  ◀── the same core, run on the server for people who only ask
        │ questions, answers, team lists (HTTPS)
        ▼
 relay (relay/server.py): log in by mail code, teams, conversations stored encrypted
```

| Folder | What it is |
|---|---|
| `coteam3/`, `run.py` | The core, which runs on each person's computer. It logs in at a relay, takes in questions, has the coding agent write drafts through a read-only tool server, and serves the page the app shows on 127.0.0.1. Python 3.9+, standard library only |
| `desktop-app/` | The Mac app: an Electron shell around the core, with the window, the menu bar icon, notifications and the quick-question window. See [desktop-app/README.md](desktop-app/README.md) (Chinese) |
| `relay/` | The relay every member of a team connects to, the page for a browser, and the admin page. See [relay/README.md](relay/README.md) |
| `tests/` | Tests for the core and the relay, in both languages |

## Run your own relay

A company can run the relay on its own server, with its own mail server: `relay/server.py` is one Python file. In the
app, **Use your company's own server** on the login screen takes its address.

![The admin page: invitation codes and how people who ask get one (the admin page is in Chinese only)](.github/screenshots/zh-admin.png)

[relay/README.md](relay/README.md) has every option, a Fly.io example, backups and the admin page: invitation codes,
teams and users, usage numbers and the service's state. It never shows anyone's conversations. Invitation codes are
optional (`--invite-codes`), and so is the page for a browser (`--web`).

## Run it from source

On one computer:

```bash
python3 relay/server.py --dev                           # a relay that prints login codes instead of mailing them
python3 run.py --relay http://127.0.0.1:8787            # the core; its page opens in the browser
```

For a second person on the same computer, start another core with its own folder and port:
`python3 run.py --relay http://127.0.0.1:8787 --data /tmp/coteam3-b --port 8767`.

The Mac app from source (Node 22.12+):

```bash
cd desktop-app && npm ci && COTEAM3_RELAY=http://127.0.0.1:8787 npm start
```

Tests:

```bash
python3 -m unittest discover -s tests          # the core and the relay
cd desktop-app && npm test                     # the Mac app's shell (after npm ci)
```

## License and name

The code is under the [MIT License](LICENSE). The name Co Team 3, its logos and icons are not; see
[TRADEMARK.md](TRADEMARK.md). If you publish a fork or run it as a service, use your own name and icons.

Security problems: please report them privately, as [SECURITY.md](SECURITY.md) says. Contributions:
[CONTRIBUTING.md](CONTRIBUTING.md).

Claude Code, Codex, Cursor, Qwen Code, OpenCode, DSH, Grok Build and Pi are trademarks of their owners. Co Team 3 is
not affiliated with them.
