// Where the windows may go and what the session may load, tried without a screen: `node --test`.
// Electron itself is not needed: what it would hand to guard.js is stood in for by small objects.
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const os = require('os')
const path = require('path')
const { EventEmitter } = require('events')
const { pathToFileURL } = require('url')

// guard.js writes "refused" lines of the session into the log: they go to a file of the test's own.
const logFile = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'coteam3-guard-test-')), 'shell.log')
process.env.COTEAM3_SHELL_LOG = logFile
test.after(() => fs.rmSync(path.dirname(logFile), { recursive: true, force: true }))

const guard = require('../src/guard')

const ORIGIN = 'http://127.0.0.1:5123'

// How much was written down as refused is counted in one place for all windows: each test starts from nothing.
test.beforeEach(() => guard.reset())

// ---- decide

test('decide: the main window stays on the core\'s pages', () => {
  for (const url of [ORIGIN, ORIGIN + '/', ORIGIN + '/index.html?state=a&code=b', ORIGIN + '/quick', ORIGIN + '/quick/close', ORIGIN + '/quick/open?peer=x', ORIGIN + '/#top']) {
    assert.equal(guard.decide('main', ORIGIN, url), 'allow', url)
  }
})

test('decide: Google\'s consent page leaves the main window for the browser', () => {
  assert.equal(guard.decide('main', ORIGIN, 'https://accounts.google.com/o/oauth2/v2/auth?client_id=x'), 'outside')
  assert.equal(guard.decide('main', ORIGIN, 'https://accounts.google.com:443/'), 'outside')
  assert.equal(guard.decide('main', ORIGIN, 'https://mcp.notion.com/authorize?client_id=x&state=y'), 'outside')
  assert.equal(guard.decide('main', ORIGIN, 'https://mcp.notion.com/token'), 'deny')
  assert.equal(guard.decide('main', ORIGIN, 'http://mcp.notion.com/authorize'), 'deny')
  assert.equal(guard.decide('quick', ORIGIN, 'https://mcp.notion.com/authorize'), 'deny')
  assert.equal(guard.decide('main', ORIGIN, 'https://coteam3.com/'), 'outside')
  assert.equal(guard.decide('main', ORIGIN, 'https://www.coteam3.com/zh/'), 'outside')
  for (const no of ['http://coteam3.com/', 'https://coteam3.com.evil.com/', 'https://evil.com/coteam3.com', 'https://relay.coteam3.com/', 'https://coteam3.com:8443/']) {
    assert.equal(guard.decide('main', ORIGIN, no), 'deny', no)
  }
  assert.equal(guard.decide('quick', ORIGIN, 'https://coteam3.com/'), 'deny')
  assert.equal(guard.decide('main', ORIGIN, 'HTTPS://ACCOUNTS.GOOGLE.COM/'), 'outside')
})

test('decide: everything else is refused in the main window', () => {
  const refused = [
    'http://127.0.0.1:5123.evil.com/', // starts like the core's address
    'http://127.0.0.1:5123@evil.com/',
    'http://localhost:5123/', // the other spelling
    'http://127.0.0.1:5124/', // another port
    'http://127.0.0.1/',
    'https://127.0.0.1:5123/',
    'http://[::1]:5123/',
    'http://0x7f.0.0.1:5124/',
    'blob:http://127.0.0.1:5123/1b9d6bcd',
    'file:///etc/passwd',
    'file:///Applications/Co%20Team%203.app/Contents/Resources/app.asar/pages/failed.html',
    'javascript:alert(1)',
    'data:text/html,<p>hi',
    'about:blank',
    'ws://127.0.0.1:5123/',
    'https://accounts.google.com.evil.com/',
    'https://accounts.google.com@evil.com/',
    'https://evil.com/accounts.google.com',
    'https://evil.com/?next=https://accounts.google.com',
    'http://accounts.google.com/', // not https
    'https://accounts.google.com:8443/',
    'https://google.com/',
    'https://www.google.com/',
    'https://example.com/',
    'lat://open',
    'not an address',
    '',
    '//127.0.0.1:5123/',
  ]
  for (const url of refused) assert.equal(guard.decide('main', ORIGIN, url), 'deny', url)
})

test('decide: with no core (the page that says so) nothing is allowed, not even Google', () => {
  for (const origin of [null, undefined]) {
    assert.equal(guard.decide('main', origin, ORIGIN + '/'), 'deny')
    assert.equal(guard.decide('main', origin, 'https://accounts.google.com/'), 'deny')
    assert.equal(guard.decide('main', origin, 'file:///x/failed.html'), 'deny')
    assert.equal(guard.decide('quick', origin, ORIGIN + '/quick/close'), 'deny')
    assert.equal(guard.decide('quick', origin, ORIGIN + '/quick'), 'deny')
  }
})

test('decide: the quick question window asks to be put away', () => {
  assert.equal(guard.decide('quick', ORIGIN, ORIGIN + '/quick/close'), 'close')
  assert.equal(guard.decide('quick', ORIGIN, ORIGIN + '/quick/close?x=1'), 'close')
})

test('decide: the quick question window asks for the main window, with or without a colleague', () => {
  assert.deepEqual(guard.decide('quick', ORIGIN, ORIGIN + '/quick/open'), { open: null })
  assert.deepEqual(guard.decide('quick', ORIGIN, ORIGIN + '/quick/open?peer='), { open: null })
  assert.deepEqual(guard.decide('quick', ORIGIN, ORIGIN + '/quick/open?peer=xiao-wang'), { open: 'xiao-wang' })
  assert.deepEqual(guard.decide('quick', ORIGIN, ORIGIN + '/quick/open?peer=' + encodeURIComponent('小王 & co')), { open: '小王 & co' })
  assert.deepEqual(guard.decide('quick', ORIGIN, ORIGIN + '/quick/open?peer=' + 'p'.repeat(200)), { open: 'p'.repeat(200) })
  assert.deepEqual(guard.decide('quick', ORIGIN, ORIGIN + '/quick/open?peer=' + 'p'.repeat(201)), { open: null })
})

test('decide: the quick question window may go to the core\'s other pages and nowhere else', () => {
  assert.equal(guard.decide('quick', ORIGIN, ORIGIN + '/quick'), 'allow')
  assert.equal(guard.decide('quick', ORIGIN, ORIGIN + '/'), 'allow')
  assert.equal(guard.decide('quick', ORIGIN, ORIGIN + '/quick/closed'), 'allow')
  for (const url of [
    'http://127.0.0.1:5124/quick/close', // only the core's own address can ask the app for something
    'http://localhost:5123/quick/open?peer=x',
    'http://127.0.0.1:5123.evil.com/quick/close',
    'https://accounts.google.com/', // only the main window has a way out
    'https://example.com/quick/close',
    'javascript:void 0',
    'file:///quick/close',
    'nonsense',
  ]) {
    assert.equal(guard.decide('quick', ORIGIN, url), 'deny', url)
  }
})

// ---- guard: what happens on the events of a window's page

function page(kind) {
  const contents = new EventEmitter()
  const seen = { log: [], outside: [], closed: 0, opened: [] }
  guard.guard(contents, {
    kind,
    log: (line) => seen.log.push(line),
    outside: (url) => seen.outside.push(url),
    onClose: () => seen.closed++,
    onOpen: (peer) => seen.opened.push(peer),
  })
  // -> was the navigation stopped
  const go = (name, url, isMainFrame = true) => {
    let stopped = false
    contents.emit(name, { url, isMainFrame, preventDefault: () => (stopped = true) })
    return stopped
  }
  return { go, seen }
}

const tick = () => new Promise((resolve) => setImmediate(resolve))

test('guard: the main window', async () => {
  guard.setOrigin(ORIGIN)
  const { go, seen } = page('main')
  assert.equal(go('will-navigate', ORIGIN + '/index.html'), false)
  assert.equal(go('will-navigate', 'https://example.com/a/b?secret=1#frag'), true)
  assert.deepEqual(seen.log, ['refused: https://example.com/a/b']) // nothing after the "?" is written down
  assert.equal(go('will-navigate', 'https://accounts.google.com/o/oauth2?x=1'), true)
  await tick()
  assert.deepEqual(seen.outside, ['https://accounts.google.com/o/oauth2?x=1'])
  // sent on by a server to somewhere else
  assert.equal(go('will-redirect', 'https://evil.example/'), true)
  assert.equal(go('will-redirect', ORIGIN + '/'), false)
  assert.equal(seen.log.length, 2)
  assert.equal(seen.closed, 0)
  assert.deepEqual(seen.opened, [])
})

test('guard: the event for frames does nothing for the page itself, so nothing happens twice', async () => {
  guard.setOrigin(ORIGIN)
  const { go, seen } = page('main')
  assert.equal(go('will-frame-navigate', 'https://accounts.google.com/', true), false)
  assert.equal(go('will-frame-navigate', 'https://example.com/', true), false)
  await tick()
  assert.deepEqual(seen.outside, [])
  assert.deepEqual(seen.log, [])
})

test('guard: a frame inside the page shows the core\'s pages only and asks nothing of the app', async () => {
  guard.setOrigin(ORIGIN)
  for (const kind of ['main', 'quick']) {
    guard.reset()
    const { go, seen } = page(kind)
    assert.equal(go('will-frame-navigate', ORIGIN + '/x', false), false)
    assert.equal(go('will-frame-navigate', 'https://accounts.google.com/', false), true)
    assert.equal(go('will-frame-navigate', 'https://example.com/', false), true)
    assert.equal(go('will-frame-navigate', 'nonsense', false), true)
    assert.equal(go('will-redirect', 'https://accounts.google.com/', false), true)
    // from a frame these are plain pages of the core: the window is not put away, the main one not brought up
    assert.equal(go('will-frame-navigate', ORIGIN + '/quick/close', false), false)
    assert.equal(go('will-frame-navigate', ORIGIN + '/quick/open?peer=x', false), false)
    await tick()
    assert.deepEqual(seen.outside, [])
    assert.equal(seen.closed, 0)
    assert.deepEqual(seen.opened, [])
    assert.equal(seen.log.length, 3) // four refusals, one address twice: written down once
  }
})

test('guard: the quick question window', async () => {
  guard.setOrigin(ORIGIN)
  const { go, seen } = page('quick')
  assert.equal(go('will-navigate', ORIGIN + '/quick'), false)
  assert.equal(go('will-navigate', ORIGIN + '/quick/close'), true)
  assert.equal(seen.closed, 1)
  assert.equal(go('will-navigate', ORIGIN + '/quick/open?peer=xiao-wang'), true)
  assert.equal(go('will-navigate', ORIGIN + '/quick/open'), true)
  assert.deepEqual(seen.opened, ['xiao-wang', null])
  assert.equal(go('will-navigate', 'http://127.0.0.1:1/quick/close'), true)
  assert.equal(go('will-navigate', 'https://accounts.google.com/'), true)
  await tick()
  assert.equal(seen.closed, 1)
  assert.deepEqual(seen.outside, [])
  assert.deepEqual(seen.log, ['refused: http://127.0.0.1:1/quick/close', 'refused: https://accounts.google.com/'])
})

test('guard: the core\'s address is read anew each time, and forgotten when the core died', () => {
  guard.setOrigin(ORIGIN)
  const { go, seen } = page('main')
  assert.equal(go('will-navigate', ORIGIN + '/'), false)
  guard.setOrigin(null)
  assert.equal(go('will-navigate', ORIGIN + '/'), true)
  assert.equal(go('will-navigate', 'https://accounts.google.com/'), true)
  assert.deepEqual(seen.outside, [])
  guard.setOrigin('http://127.0.0.1:6000')
  assert.equal(go('will-navigate', ORIGIN + '/'), true)
  assert.equal(go('will-navigate', 'http://127.0.0.1:6000/'), false)
})

test('guard: a long refused address is written down cut to 200 characters', () => {
  guard.setOrigin(ORIGIN)
  const { go, seen } = page('main')
  go('will-navigate', 'https://example.com/' + 'a'.repeat(500))
  assert.equal(seen.log[0].length, 'refused: '.length + 200)
})

// ---- lockDown: what the session may ask for

function session() {
  const s = new EventEmitter()
  s.webRequest = { onBeforeRequest: (fn) => (s.filter = fn) }
  s.setPermissionRequestHandler = (fn) => (s.request = fn)
  s.setPermissionCheckHandler = (fn) => (s.check = fn)
  s.setProxy = (how) => ((s.proxy = how), Promise.resolve())
  // -> was the request let through
  s.may = (url) => {
    let answer = null
    s.filter({ url }, (a) => (answer = a))
    return answer.cancel === false
  }
  return s
}

const FAILED = '/Applications/Co Team 3.app/Contents/Resources/app.asar/pages/failed.html'
const FAILED_URL = pathToFileURL(FAILED).href

test('lockDown: the built app loads the core\'s pages, the page that says the core did not start, and nothing else', () => {
  const s = session()
  guard.lockDown(s, FAILED_URL, true)
  guard.setOrigin(ORIGIN)
  const written = () => (fs.existsSync(logFile) ? fs.readFileSync(logFile, 'utf8').split('\n').filter(Boolean) : [])
  const before = written().length

  for (const url of [ORIGIN + '/', ORIGIN + '/api/state?x=1', ORIGIN + '/static/app.js', FAILED_URL, FAILED_URL + '?a=1#b', 'data:image/png;base64,AAAA', 'blob:' + ORIGIN + '/1b9d', 'about:blank', 'about:srcdoc']) {
    assert.equal(s.may(url), true, url)
  }
  const refused = [
    'https://example.com/',
    'http://example.com/pixel.gif',
    'http://localhost:5123/',
    'http://127.0.0.1:5124/',
    'http://127.0.0.1:5123.evil.com/',
    'https://127.0.0.1:5123/',
    'https://accounts.google.com/', // it opens in the browser; the app's own session never asks for it
    'ws://127.0.0.1:5123/socket',
    'wss://example.com/',
    'file:///etc/passwd',
    'file:///Applications/Co%20Team%203.app/Contents/Resources/app.asar/pages/other.html',
    FAILED_URL + '/../../../../../../../etc/passwd',
    'devtools://devtools/bundled/inspector.html',
    'chrome-extension://abc/x.js',
    'chrome://settings/',
    'ftp://example.com/',
    'lat://x',
    'nonsense',
  ]
  for (const url of refused) assert.equal(s.may(url), false, url)

  const lines = written()
  // one line for each refused address; two of the above name the same file (/etc/passwd)
  assert.equal(lines.length - before, refused.length - 1)
  assert.match(lines[before], /^\d+ refused: https:\/\/example\.com\/$/)
})

test('lockDown: with no core, only the page that says so', () => {
  const s = session()
  guard.lockDown(s, FAILED_URL, true)
  guard.setOrigin(null)
  assert.equal(s.may(FAILED_URL), true)
  assert.equal(s.may(ORIGIN + '/'), false)
  assert.equal(s.may('http://127.0.0.1/'), false)
})

test('lockDown: a run from the repository may also load the developer tools', () => {
  const s = session()
  guard.lockDown(s, FAILED_URL, false)
  guard.setOrigin(ORIGIN)
  assert.equal(s.may('devtools://devtools/bundled/inspector.html'), true)
  assert.equal(s.may('chrome-extension://abc/x.js'), true)
  assert.equal(s.may('https://example.com/'), false)
})

test('lockDown: no permission is given, nothing is downloaded, no proxy is used', () => {
  const s = session()
  guard.lockDown(s, FAILED_URL, true)
  let given = null
  s.request({}, 'notifications', (ok) => (given = ok))
  assert.equal(given, false)
  assert.equal(s.check({}, 'clipboard-read', ORIGIN), false)
  let stopped = false
  s.emit('will-download', { preventDefault: () => (stopped = true) })
  assert.equal(stopped, true)
  assert.deepEqual(s.proxy, { mode: 'direct' })
})

// ---- the page that says the core did not start, in a folder with an unusual name

test('lockDown: the page that says the core did not start loads however its folder\'s name is spelled', () => {
  // [folder name, the same name as a browser writes it, the same name with everything encoded]
  const names = [
    ['~x/Co Team 3 [旧].app', '~x/Co%20Team%203%20[%E6%97%A7].app', '%7Ex/Co%20Team%203%20%5B%E6%97%A7%5D.app'],
    ['a^b', 'a^b', 'a%5Eb'],
    ['a|b', 'a|b', 'a%7Cb'],
  ]
  for (const [name, plain, encoded] of names) {
    const s = session()
    guard.lockDown(s, pathToFileURL('/A/' + name + '/pages/failed.html').href, true)
    guard.setOrigin(null)
    for (const spelled of [plain, encoded]) {
      assert.equal(s.may('file:///A/' + spelled + '/pages/failed.html'), true, spelled)
      assert.equal(s.may('file:///A/' + spelled + '/pages/failed.html?a=1#b'), true, spelled)
      // and still nothing else
      assert.equal(s.may('file:///A/' + spelled + '/pages/other.html'), false, spelled)
      assert.equal(s.may('file:///A/' + spelled + '/pages/failed.html/../../../../../etc/passwd'), false, spelled)
      assert.equal(s.may('file:///A/' + spelled + '/pages%2Ffailed.html'), false, spelled) // an encoded "/"
      assert.equal(s.may('file://evil/A/' + spelled + '/pages/failed.html'), false, spelled) // on another computer
    }
    assert.equal(s.may('file:///etc/passwd'), false)
    assert.equal(s.may('file:///A/pages/failed.html'), false)
  }
})

test('lockDown: an address of the failed page that names no file lets no file through', () => {
  for (const bad of ['not an address', 'http://127.0.0.1:1/failed.html', 'file://host/x/failed.html', '']) {
    const s = session()
    guard.lockDown(s, bad, true)
    guard.setOrigin(null)
    assert.equal(s.may('file:///x/failed.html'), false, bad)
    assert.equal(s.may(FAILED_URL), false, bad)
  }
})

// ---- how much of what was refused is written down

test('refused: within a minute an address is written down once and at most 20 are; the rest is counted', () => {
  let now = 1000000
  guard.reset(() => now)
  guard.setOrigin(ORIGIN)
  const s = session()
  guard.lockDown(s, FAILED_URL, true)
  const written = () => (fs.existsSync(logFile) ? fs.readFileSync(logFile, 'utf8').split('\n').filter(Boolean) : [])
  const before = written().length
  const { go, seen } = page('main')

  // a page asks 500 times for the same picture, with another "?" each time: one line
  for (let i = 0; i < 500; i++) assert.equal(s.may('https://x.invalid/pixel.gif?i=' + i), false)
  assert.equal(written().length - before, 1)
  // and for 1000 different ones: 19 more lines, the windows' refusals counted with the session's
  for (let i = 0; i < 1000; i++) assert.equal(s.may('https://x.invalid/' + i), false)
  assert.equal(written().length - before, 20)
  assert.equal(go('will-navigate', 'https://example.com/'), true) // refused all the same, only not written down
  assert.deepEqual(seen.log, [])

  // just before the minute is over: still nothing
  now += 59999
  assert.equal(s.may('https://x.invalid/late'), false)
  assert.equal(written().length - before, 20)

  // the next minute: first how many were left out, then lines again, the same address too
  now += 1
  assert.equal(go('will-navigate', 'https://example.com/'), true)
  assert.deepEqual(seen.log, ['refused: 1482 more (not written down)', 'refused: https://example.com/'])
  assert.equal(s.may('https://x.invalid/pixel.gif'), false)
  const lines = written()
  assert.equal(lines.length - before, 21)
  assert.match(lines[lines.length - 1], /^\d+ refused: https:\/\/x\.invalid\/pixel\.gif$/)

  // a minute in which nothing was left out says nothing about it
  now += 60000
  assert.equal(go('will-navigate', 'https://example.org/'), true)
  assert.deepEqual(seen.log.slice(2), ['refused: https://example.org/'])
})
