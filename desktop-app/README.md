# Mac 应用（Electron 版）

这个文件夹是 Co Team 3 的 Mac 应用外壳：一个窗口、菜单栏图标、通知和「快捷提问」小窗。
真正干活的是上一层的 `run.py` 和 `coteam3/`（下面叫「背后的程序」），外壳只负责把它启动起来、显示它的页面。

## 文件在哪

- `src/`：外壳的代码。`main.js` 是入口；`core.js` 启动背后的程序；`watch.js` 每隔几秒问一次有没有新消息；`guard.js` 管窗口能访问哪些地址；其余是窗口、菜单栏图标、菜单。
- `pages/failed.html`：背后的程序没启动成功时显示的那一页。
- `assets/`：`icon.icns` 是应用图标，`tray.png` 是菜单栏图标。
- `scripts/`：打包用的脚本，下面逐个讲。
- `test/`：不需要屏幕的自动检查。
- `build/`、`out.noindex/`、`node_modules/`：运行脚本后生成的，可以随时删掉重来。

## 第一次准备

需要 Node 22.12 以上（这台 Mac 是 22.22.0）。

```bash
cd desktop-app
npm ci          # 按 package-lock.json 装工具
```

- `package-lock.json` 里记录的下载地址是公开的 npm 源 `registry.npmjs.org`。配了别的源（镜像）时，npm 会自动换成你配的那个，校验值不变。
- Electron 本体（约 115 MB 的压缩包）不在 npm 里，第一次 `npm start` 或打包时才从 GitHub 的 Electron 官方发布页下载，下载后会核对校验值。想提前下好：`npx install-electron`。

## 从源码直接运行

```bash
npm start
```

- 背后的程序直接用仓库根目录的代码，改了 Python 代码重启就生效。
- 用哪个 Python：先看环境变量 `COTEAM3_PYTHON`；没有就用 `build/python`（跑过 `sh scripts/prepare.sh` 才有）；再没有就用这台 Mac 自带的。
- 自带的 `/usr/bin/python3` 可能太旧，这时窗口会显示「没有启动成功」那一页，用 `COTEAM3_PYTHON=/某个/python3 npm start` 解决。
- 这种方式下「登录这台 Mac 时自动打开」不可用，勾选后会自动取消。

### 不想碰到正式数据时

从源码运行的这一份和「应用程序」里装好的 Co Team 3 用的是同一个数据文件夹、同一个钥匙串条目、同一个日志文件。
所以试用前要么先退出装好的那份，要么让这次运行用临时位置：

```bash
COTEAM3_DATA=/tmp/coteam3-data COTEAM3_SHELL_LOG=/tmp/coteam3-shell.log COTEAM3_SHELL_DATA=/tmp/coteam3-shell npm start
```

- `COTEAM3_DATA`：背后的程序的数据放哪。
- `COTEAM3_SHELL_LOG`：外壳的日志写到哪。
- `COTEAM3_SHELL_DATA`：浏览器内核自己的文件夹放哪（只在从源码运行时有效）；设了它，才能和一个已安装的 Electron 版同时开着。

### 自动检查

```bash
npm test
```

不会弹出窗口。检查用 `COTEAM3_PYTHON` 指定的 Python，没设就用 `python3`。

## 打一个只在这台 Mac 上用的应用（不签名）

需要 `uv`（用来下载应用自带的 Python）。

```bash
npm run app
open "out.noindex/Co Team 3-darwin-arm64/Co Team 3.app"
```

`npm run app` 依次做三件事：

1. `scripts/prepare.sh`：把应用自带的 Python（约 37 MB）和背后的程序放进 `build/`。
2. `scripts/pack.mjs --unsigned`：打包成 `.app`，关掉 Electron 里用不到的危险开关，再做一个「没有署名」的封存。
3. `scripts/check.sh --unsigned`：只读不运行地检查成品，有一项不对就报错。

这种应用有三点和正式版不同，属于正常现象：

- 通知多半不显示，日志里是 `notification: … (not shown)`。
- 「登录这台 Mac 时自动打开」可能不起作用，即使日志写了 `open at login: true (set)` 也不能信。
- 拷到别的 Mac 上打不开。

## 打给别人用的正式版

```bash
npm run release                       # 打包、签名、检查
npm run release -- --notarize         # 再送给 Apple 检查（公证），通过后做出供下载的安装镜像，镜像也送 Apple 检查
npm run release -- --only-notarize    # 不重新打包，只把已经打好的送给 Apple，再做安装镜像
```

- 签名用的是这台 Mac 钥匙串里的 Developer ID 证书。用哪一张由环境变量 `APPLE_SIGNING_IDENTITY` 指定；不设时读 `~/.config/coteam3/release.env` 里同名的一行（例如 `APPLE_SIGNING_IDENTITY="Developer ID Application: 你的名字 (TEAMID1234)"`，这个文件不入库）；两处都没有就报错、不打包。`security find-identity -v -p codesigning` 能列出钥匙串里的证书。第一次用新工具签名时，macOS 可能弹一次窗口要钥匙串密码。
- 公证要用钥匙串里名为 `lat-notary` 的凭据（可以用 `COTEAM3_NOTARY_PROFILE` 换名字）。公证会把应用上传给 Apple，压缩包大约 130–150 MB，等几分钟。
- 成品有两个：应用 `out.noindex/Co Team 3-darwin-arm64/Co Team 3.app`，和供下载的安装镜像 `out.noindex/Co-Team-3-<版本>-arm64.dmg`（约 135 MB）。给别人的是镜像。

### 安装镜像

镜像里只有应用和一个指向「应用程序」文件夹的链接：打开镜像，把应用拖到链接上就装好了。

```bash
npm run dmg                           # 用 out.noindex/ 里已经公证过的应用做镜像，签名、检查，不送 Apple
npm run dmg -- --notarize             # 再把镜像送给 Apple，通过后把放行凭证嵌进镜像
npm run dmg -- --check 某个.dmg        # 只检查一个已有的镜像，不制作、不上传
```

- 只用公证过的应用做镜像：应用没有 Apple 的放行凭证时，脚本直接报错，不出镜像。
- 镜像和应用用同一张证书签名、同一份公证凭据。
- 检查的内容：镜像完整、签名和时间戳、里面只有应用和链接、里面的应用签名有效并带放行凭证、文件名里的版本号和应用一致；公证过的镜像还要过系统门禁的评估。
- 还没做：镜像窗口的背景图和图标的固定位置。现在打开镜像，访达按它平常的方式显示这两个图标。

单独检查一个成品：

```bash
sh scripts/check.sh "out.noindex/Co Team 3-darwin-arm64/Co Team 3.app"              # 正式版
sh scripts/check.sh --unsigned "out.noindex/Co Team 3-darwin-arm64/Co Team 3.app"   # 不签名的
```

它检查这些：

- 签名完整，打包后没有被改过。
- 应用里每一个程序和库都由同一张证书签名、带 Apple 的时间戳、开了强化运行时（不签名的版本跳过这一条）。
- 自带的 Python 没有任何额外权限（不签名的版本跳过）。
- 应用里没有任何文件提到这台电脑的个人文件夹，也没有指向应用外面的链接。
- 自带的 Python、背后的程序、代码包都在；代码包里只有外壳自己的代码。
- 应用标识是 `com.coteam3.app`，版本以 `package.json` 为准（现在是 `0.1.1`，要和 `coteam3/__init__.py` 里的一致），最低系统版本不低于 macOS 13。
- Electron 的九个开关和 `scripts/pack.mjs` 里设的一致。

## 打包后应用打不开怎么办

打包之后不能再改 `app.asar` 或 `Info.plist`，改了应用就不启动，只能重新打包。
如果一个没被改过的成品仍然打不开，按下面顺序一次放宽一项，重新打包再试，并在这里记下放宽了哪一项：

1. 在 `scripts/pack.mjs` 的 `packager({...})` 里加 `asarIntegrityDigest: false`。
2. 把开关 `EnableEmbeddedAsarIntegrityValidation` 改成 `false`。
3. 把开关 `GrantFileProtocolExtraPrivileges` 改成 `true`。

改第 2、3 项时，`scripts/check.sh` 里期望的开关列表要一起改。

到目前为止：还没有打过包，以上三项都没有放宽。

## 用的工具和版本

| 工具 | 版本 | 说明 |
|---|---|---|
| Electron | 45.5.0 | 方案里写的是 45.6.1；公司 npm 源里目前取不到 45.6.x（能取到的最新一版是 45.5.0），所以先用 45.5.0。源里有了之后改 `package.json` 再 `npm install` 即可。 |
| @electron/packager | 20.3.1 | 打包。 |
| @electron/osx-sign | 2.7.2 | 签名。这个版本的函数叫 `sign`（1.x 叫 `signAsync`），`pack.mjs` 两种都认。 |
| @electron/asar | 4.3.4 | 查看代码包里有什么。 |
| @electron/fuses | 2.1.3 | 设置和读取 Electron 的开关。 |

`osx-sign` 和 `asar` 的版本就是 `packager` 20.3.1 自己带进来的那一份，所以各只装了一份。

## 维护时要知道的

- 应用里没有系统 Python 这条退路：打好的应用里找不到自带的 Python 就直接报 `no python3 in the app`。
- 窗口只能访问背后的程序那一个地址，其他请求全部拒绝，日志里记一行 `refused: …`。同一个地址一分钟内只记一次，一分钟最多记 20 个地址；没记下的只计数，下一分钟第一次再有拒绝时补一行 `refused: <数量> more (not written down)`。
- 正式版的菜单里没有「重新载入」和开发者工具，只有从源码运行时有。
- 「快捷提问」的快捷键只认三种：`alt+shift+space`、`ctrl+shift+space`、`alt+shift+a`。在 `coteam3/app.py` 里加了新的快捷键，要在 `src/watch.js` 的 `accelerator` 里加一行对应写法，否则日志会写 `quick question: <键> (not known to this app)`，快捷键不生效。
- 外壳做了什么都写在 `~/Library/Logs/Co Team 3/shell.log`；除了每一步做了什么，还有四种：`the core ended on its own`、`refused: …`、`quick question: … (not known to this app)`、`open at login status: …`。
- 没有的：外壳自动更新（只提示有新版本）、网址协议、文件关联、记住窗口位置、背后的程序自动重启。

## 还没有在屏幕上验证过的

这一版的代码和脚本写完时，没有启动过窗口，也没有打过包。下面这些要有人看着屏幕试一次：

- 窗口左上角三个按钮的位置、拖动窗口、对话框打开时的拖动和点击。
- 菜单栏图标的左键、右键菜单和勾选状态。
- 快捷键呼出小窗后输入框能不能直接打字，失去焦点后是否收起。
- 正式签名版里通知的权限询问、显示和点击；不签名版里通知到底显不显示。
- 公证过的版本里「登录这台 Mac 时自动打开」是否真的生效。
- 打好的应用能不能启动（上面「打包后应用打不开怎么办」就是为这个准备的）。
- Intel 芯片的版本（`COTEAM3_ARCH=x86_64`）两个外壳都没试过；`pack.mjs` 现在只打 Apple 芯片的版本。
