# Security

Co Team 3's relay keeps teams' conversations, and the core runs a coding agent on people's computers. A hole in
either can expose what a team said or what is on someone's Mac, so please report one privately.

## How to report

Use GitHub's private reporting: the repository's **Security** tab → **Report a vulnerability**. Please do not open a
public issue, pull request or discussion for it.

Say what can be done, and how: the request or steps, which version (the app's: Get Info on Co Team 3 in the Finder; the
relay's: at `/v1/health`), and what someone gains by it.

You will get an answer within a week. Once it is fixed, the fix is released and the report made public, with your
name if you want it there.

## What counts

- Reading or changing another team's, or another person's, conversations, members or settings.
- Logging in as someone else; getting past the invitation code or the admin page's check.
- Making the agent change files, run commands, or read what its owner switched off.
- Reaching the core on `127.0.0.1` from a web page, or from another account on the same computer.
- Anything in the page for a browser (`relay/web.py`) that reaches the server's files or another person's core.

Not a hole, but how it is meant to be: whoever runs a relay can technically read what it keeps (it is encrypted at
rest, not end to end). [relay/README.md](relay/README.md) says what is kept and who can read it.

Please test against a relay you run yourself (`python3 relay/server.py --dev`), not against the official one.

---

# 安全问题（中文）

中转服务保存着团队的对话，核心在每个人的电脑上运行编程 Agent。任何一处有漏洞，都可能泄露团队的对话或电脑上的资料，所以请私下报告。

- **怎么报**：在仓库的 **Security** 标签页点 **Report a vulnerability**。请不要发公开的 issue、PR 或讨论。
- **写什么**：能做到什么、怎么做到（请求或步骤）、哪个版本（应用的：在访达里对 Co Team 3 点「显示简介」；中转服务的：`/v1/health`）、攻击的人能得到什么。
- **多久回**：一周内回复。修好后发布新版，再公开这份报告；你愿意的话写上你的名字。
- **请在自己跑的中转服务上测**（`python3 relay/server.py --dev`），不要拿官方服务测。

运行中转服务的人技术上能读到它保存的内容（存储加密，不是端到端加密），这是设计如此，不算漏洞。保存了什么、谁能读到，见 [relay/README.zh-CN.md](relay/README.zh-CN.md)。
