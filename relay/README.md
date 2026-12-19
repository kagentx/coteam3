# The relay: how it is run

[中文](README.zh-CN.md)

**Who this is for**: whoever runs a relay: a company that runs its own for its people, or the author, who runs the
official one at `https://relay.coteam3.com`. This page says what it does, which options it has, how it is put
online and how it is looked after.

The Mac app connects to the official relay unless it is told another: on the login screen, "使用公司自己的服务" (use
your company's own server) takes the address of yours. Running it from source, `COTEAM3_RELAY=https://...` does the
same.

## What it does

- Lets a person in by a code sent to their mail address.
- Keeps each team's list: who is in it, who its admins are, its rules, who is invited.
- Keeps the conversations, encrypted where they are kept. So someone who logs in on another computer finds them there.
- Keeps each team's plan and how many people it may have; a team that is full invites nobody.
- Counts, day by day, how much it is used: how many accounts were here, how many questions and answers were written.

## Try it on one computer

Python 3.9 or later.

```bash
python3 relay/server.py --dev
```

`--dev` sends no mail: the login code is printed in the terminal. `Relay listening on http://127.0.0.1:8787` means it
is up.

## Run it for real

That needs one package, for the encryption of what is kept (AES-256-GCM). Without it the relay does not start;
`--dev` does without.

```bash
python3 -m pip install cryptography
```

And a mail server:

```bash
export RELAY_SMTP_HOST=smtp.resend.com
export RELAY_SMTP_PORT=587
export RELAY_SMTP_USER=resend
export RELAY_SMTP_PASS=...
export RELAY_SMTP_FROM=login@example.com
python3 relay/server.py --host 0.0.0.0 --port 8787 --data /data
```

| Option | Environment | What it does |
| --- | --- | --- |
| `--data` | `RELAY_DATA` | The folder for the database `relay.db` and the relay's key `relay.key` |
| `--key-file` | `RELAY_KEY` | Where the relay's key is, when it is kept elsewhere (see "Encryption at rest") |
| `--free-seats` | `RELAY_FREE_SEATS` | How many people a team on the free plan may have. Default 3; 0 for no limit |
| `--mail-per-day` | `RELAY_MAIL_PER_DAY` | The most mails to send in a day; after that none goes out and the app says so. Default: no limit |
| `--mail-per-day-new` | `RELAY_MAIL_PER_DAY_NEW` | Of those, the most that go to people who are in no team yet (login codes, invitation codes): however many ask for a code, the members of teams can still log in. Default: no share of their own |
| `--client-ip-header` | `RELAY_CLIENT_IP_HEADER` | Behind a proxy: the header the real client address is in. Limits go by it. Leave it unset without a proxy |
| `--allow-domains` | `RELAY_ALLOW_DOMAINS` | Only these mail domains may log in. The official relay sets none: anyone may |
| `--host`, `--port` | | Where it listens. Default `127.0.0.1:8787` |
| | `RELAY_APP_URL` | Where the app is downloaded: written into the invitation mail, and shown to an app that is too old (`--min-app`) |
| `--admins` | `RELAY_ADMINS` | The mail addresses that may use the admin page at `/admin`, separated by commas. Unset: there is no such page |
| `--invite-codes` | `RELAY_INVITE_CODES=1` | A team is started with an invitation code only. On at the official relay; a company's own usually leaves it off |
| `--signup-url` | `RELAY_SIGNUP_URL` | With `--invite-codes`: where someone without a code asks for one; the app links to it. Unset: the app says to ask whoever runs the relay |
| `--team-mb` | `RELAY_TEAM_MB` | How much one team may keep on the relay, in MB. Default 200; 0 for no limit |
| `--session-days` | `RELAY_SESSION_DAYS` | A login nobody used for this many days is over. Default 90; 0 for never |
| `--min-app` | `RELAY_MIN_APP` | Apps older than this version are told to update. Default: none |
| `--tz-hours` | `RELAY_TZ_HOURS` | Where a day begins for what is counted by the day, in hours east of UTC. Default 0 |
| `--web` | `RELAY_WEB=1` | Also serve the page for a browser at the relay's own address (anything but `/v1/` and `/admin`): people who did not install the Mac app ask and answer there themselves. Needs `coteam3/` beside `relay/` (as in the repository and the image) |
| `--web-url` | `RELAY_WEB_URL` | With `--web`: the address people open it at, written into the invitation mail |
| `--web-dir` | `RELAY_WEB_DIR` | With `--web`: where what a browser's person has open is kept while they use it (opened conversations). Default: a folder in the temporary one, emptied when the relay starts; keep it off the volume the database is on |

The relay speaks HTTP only; something that speaks HTTPS stands in front of it (Fly.io brings that).

Limits built in: one client address asks for 20 codes an hour at most, one mail address for 6, and a team invites 50
people a day at most.

### The admin page

With `--admins` set, open the relay's address followed by `/admin`. Sign in with one of the named addresses; a code is
mailed to it, and the login is over after 12 hours. The page has four parts:

- **Invitation codes**: make them, void them, or mail one each to a list of addresses. A code is five letters and
  digits; it starts one team, once.
- **Teams and accounts**: each team's people, when it was last used, how many questions and answers; give a team more
  seats, name an admin, switch an account off, delete a team.
- **Numbers**: how many teams got to each step from invitation to still being here a week later, and the days one by one.
- **The relay**: its version, how many apps are open, the size of the database, the mails sent today, the last backup,
  and what was done on this page lately.

Like the commands below, the page opens nothing that is kept: it shows counts, names, addresses and times.

The relay writes one line per request to its output: the method, the kind of request, how it ended, how long it took.
No address and nothing anybody wrote is in it; the waiting every open app does, and the health check, are left out.

## What the operator types

Each of these does one thing and exits. They can be run on the data folder of a relay that is running; they need
neither the relay's key nor a look into any conversation.

| Command | What it does |
| --- | --- |
| `--teams` | Lists every team: id, plan, seats taken and seats it has, admins |
| `--set-plan TEAM free` or `paid` | Puts a team on a plan. With `--seats N`, this one team may have N people |
| `--stats` | Says how much the relay is used. `--days N`: how many days are listed one by one (default 14) |
| `--set-admin TEAM EMAIL` | Makes a member of a team its admin |
| `--backup FILE` | Writes a whole copy of the database to one file |
| `--new-codes N` | Makes N invitation codes and prints them. `--note TEXT` says what they are for |
| `--codes` | Lists the invitation codes and what became of each |
| `--delete-team TEAM --confirm NAME` | Deletes a team and all it keeps, for good |

`--teams` and `--stats` print JSON with `--json`.

### Plans and seats

- There are two plans: `free` (what a new team is on) and `paid`.
- A team on the free plan may have 3 people (`--free-seats`). A team on the paid plan as many as it likes.
- **Seats taken = people who are in + people who are invited and not in yet.** An invitation taken back, a member who
  leaves or is taken out: the seat is free again.
- When those invited do not all fit, none of them is invited, and the app says how many the team may have and how
  many seats are left.
- A team with more people than it may have (put back on the free plan, say) keeps them all. It invites nobody, and
  those invited before do not get in.

There is no automatic payment yet. When a team has paid:

```bash
python3 relay/server.py --data /data --teams
python3 relay/server.py --data /data --set-plan <team id> paid
```

A number for one team, 10 people say:

```bash
python3 relay/server.py --data /data --set-plan <team id> paid --seats 10
```

The members' apps see the new plan within 25 seconds. The change is written into the team's history, which its
members can read.

### How much it is used

```bash
python3 relay/server.py --data /data --stats
```

It answers:

- How many teams there are, free and paid; how many of them asked or answered something in the last 7 days.
- How many accounts are in a team, how many are invited and not in yet, how many are logged in and in no team.
- How many accounts had the app open and were logged in: today, in the last 7 days, in the last 30.
- How many questions and answers were written: in all, in the last 7 days, day by day.

To read the numbers right:

- "Had the app open" means the account sent the relay a request that day. An open app does so by itself, so this is
  not "asked or answered something that day".
- A question or an answer is counted when it is first written, and stays counted when the conversation is deleted.
- Days are UTC days.
- Only accounts and file names are counted; no conversation is opened.
- Counting began the day this was put in; nothing earlier is in it.

### When the admin cannot be reached

A team's admin is a role on an account: logging in on another computer keeps it. When the only admin has left and
their mail address is gone too:

```bash
python3 relay/server.py --data /data --set-admin <team id> <member's address>
```

The member has to be in the team already. What was done is written into the team's history, which every member can
read.

## Encryption at rest

- Conversations are encrypted in the database. Each team has a key of its own, and that key is locked with the
  relay's key.
- The relay's key is made the first time it starts, by default in `relay.key` in the data folder, readable only by
  the account that runs the relay.
- A key beside the database guards a copy of the database alone (a backup). To guard the whole disk, keep the key
  elsewhere: name the file with `--key-file`, or put it into `RELAY_KEY` (32 bytes, base64). The official relay uses
  `RELAY_KEY`.
- **Keep backups of the database and the key in different places. Without the key, nothing in the database can be
  read again.**

## Who can read a conversation

| Who | Can they read it |
| --- | --- |
| The two people of the conversation | Yes, also after logging in on another computer |
| Other members of the team, admins | No: the relay does not give them other people's conversations |
| Whoever runs the relay | Technically yes: the relay can open what it keeps |

Drafts and what an agent looked up are not uploaded; the relay does not have them.

The only way into a team is an admin's invitation. Nobody joins by having a certain mail domain.

Not encrypted in the database, and plain to whoever runs it: the teams' names, the members' addresses and names, who
has a conversation with whom and when something was written, and the counts of use.

## The files for deployment

- `fly.toml`: the configuration for Fly.io, as the official relay uses it. For your own, change the app's name, the
  addresses and the mail sender; put `RELAY_SMTP_PASS`, `RELAY_ADMINS` and `RELAY_KEY` in with `fly secrets set`.
- `Dockerfile`: the relay with the encryption package, and the app's own code for the page for a browser. Built from the
  repository's root: `fly deploy --config relay/fly.toml --dockerfile relay/Dockerfile --ha=false`. `.dockerignore` at the
  root lets only what it needs go to the builder.
- `backup.sh`: copies the database from Fly.io to this computer; to be run once a day.

## Tests

```bash
python3 -m unittest discover -s tests
```
