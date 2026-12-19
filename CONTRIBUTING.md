# Contributing

Issues and pull requests are welcome.

- **Bugs**: say what you did, what you expected and what happened instead, with the app's version and macOS's.
- **Ideas**: open an issue first, before a large change; the product is still settling, and some things are left out
  on purpose.
- **Security problems**: not as an issue; see [SECURITY.md](SECURITY.md).

## A pull request

1. Both test suites pass:

   ```bash
   python3 -m unittest discover -s tests
   cd desktop-app && npm ci && npm test
   ```

2. A change in behavior comes with a test of it. The tests read as sentences of what should happen
   (`test_an_app_too_old_for_the_relay_says_so_instead_of_going_quiet`); new ones follow that.
3. The core and the relay use Python's standard library only (the relay's `cryptography` package aside). A new
   dependency needs a reason in the pull request.
4. Nothing personal in the code or the tests: example addresses are `@example.com`, no real names, paths or keys.

## License

What you contribute is under the [MIT License](LICENSE), as the rest is. There is no contributor agreement to sign.
The name Co Team 3 and its icons are not under that license; see [TRADEMARK.md](TRADEMARK.md).

---

# 参与改进（中文）

欢迎提 issue 和 PR。

- **报 bug**：写清做了什么、本来应该怎样、实际怎样，附上应用版本和 macOS 版本。
- **提想法**：大改动先开 issue 讨论。产品还在定型，有些功能是有意不做的。
- **安全问题**：不要发 issue，见 [SECURITY.md](SECURITY.md)。
- **提 PR**：两套测试都要通过（命令见上）；改了行为要带测试；核心和中转服务只用 Python 标准库（中转服务的 `cryptography` 除外）；代码和测试里不放真实的人名、邮箱、路径和密钥。
- **许可**：你贡献的代码和其余代码一样按 MIT 许可开放，不用签贡献者协议。名字和图标不在许可里，见 [TRADEMARK.md](TRADEMARK.md)。
