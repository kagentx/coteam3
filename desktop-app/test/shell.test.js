// What the windows and the app's start do with Electron, tried without a screen: `node --test`.
// Electron itself is not loaded: `require('electron')` is answered with small objects that remember what was
// asked of them, so no window comes up.
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const os = require('os')
const path = require('path')
const Module = require('module')
const { EventEmitter } = require('events')

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'coteam3-shell-test-'))
process.env.COTEAM3_SHELL_LOG = path.join(tmp, 'shell.log')
process.env.COTEAM3_SHELL_DATA = path.join(tmp, 'data')
test.after(() => fs.rmSync(tmp, { recursive: true, force: true }))

// ---- the stand-in for Electron

const made = [] // every window made, in order
class BrowserWindow extends EventEmitter {
  constructor(options) {
    super()
    this.options = options
    this.shows = 0 // how often it was put on the screen
    this.visible = false
    this.loaded = []
    this.webContents = new EventEmitter()
    this.webContents.getURL = () => this.loaded[this.loaded.length - 1] || ''
    this.webContents.executeJavaScript = () => Promise.resolve()
    this.webContents.isDevToolsOpened = () => false
    made.push(this)
  }
  show() {
    this.shows++
    this.visible = true
  }
  hide() {
    this.visible = false
  }
  focus() {}
  center() {}
  restore() {}
  destroy() {
    this.destroyed = true
  }
  isDestroyed() {
    return !!this.destroyed
  }
  isVisible() {
    return this.visible
  }
  isFocused() {
    return false
  }
  isMinimized() {
    return false
  }
  isFullScreen() {
    return false
  }
  setFullScreen() {}
  loadURL(url) {
    this.loaded.push(url)
    return Promise.resolve()
  }
  loadFile(file) {
    this.loaded.push('file://' + file)
    return Promise.resolve()
  }
}

const app = new EventEmitter()
Object.assign(app, {
  isPackaged: false,
  hidden: 0,
  getPath: () => tmp,
  setPath: () => {},
  enableSandbox: () => {},
  requestSingleInstanceLock: () => true,
  quit: () => {},
  hide: () => app.hidden++,
  whenReady: () => new Promise(() => {}), // never ready: the test looks only at what is set up before
})
const electron = {
  app,
  BrowserWindow,
  Menu: { buildFromTemplate: () => ({ popup() {} }), setApplicationMenu() {} },
  Tray: class {},
  Notification: class {},
  nativeImage: {},
  globalShortcut: { unregisterAll() {}, register: () => true },
  session: { fromPartition: () => ({}) },
  shell: { openExternal: () => Promise.resolve() },
}
const load = Module._load
Module._load = function (request, ...rest) {
  return request === 'electron' ? electron : load.call(this, request, ...rest)
}
test.after(() => (Module._load = load))

// A copy of windows.js that has made no window yet.
function freshWindows() {
  delete require.cache[require.resolve('../src/windows')]
  made.length = 0
  return require('../src/windows')
}

const options = (extra) => ({ origin: 'http://127.0.0.1:5123', session: {}, preload: '/p.js', failed: '/failed.html', quitting: () => false, log: () => {}, ...extra })

// ---- windows.js: the main window's first time on the screen

test('windows: the main window is shown once, when its first page is ready', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const windows = freshWindows()
  windows.create(options())
  const main = made[0]
  assert.equal(main.options.show, false)
  assert.equal(main.shows, 0)
  main.emit('ready-to-show')
  assert.equal(main.shows, 1)
  main.webContents.emit('did-fail-load')
  t.mock.timers.tick(3000)
  assert.equal(main.shows, 1)
})

test('windows: with a first page that takes too long, the main window is shown after 3 seconds', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const windows = freshWindows()
  windows.create(options())
  const main = made[0]
  t.mock.timers.tick(2999)
  assert.equal(main.shows, 0)
  t.mock.timers.tick(1)
  assert.equal(main.shows, 1)
  main.emit('ready-to-show')
  assert.equal(main.shows, 1)
})

test('windows: asked for early and closed again, the main window does not come back by itself', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const windows = freshWindows()
  windows.create(options())
  const main = made[0]
  // the Dock icon is clicked before the first page is ready
  t.mock.timers.tick(500)
  windows.show()
  assert.equal(main.shows, 1)
  // its owner closes it: hidden, the app stays
  let stopped = false
  main.emit('close', { preventDefault: () => (stopped = true) })
  assert.equal(stopped, true)
  assert.equal(main.isVisible(), false)
  // then the page is ready, fails, and the 3 seconds run out: none of them brings the window back
  main.emit('ready-to-show')
  main.webContents.emit('did-fail-load')
  t.mock.timers.tick(10000)
  assert.equal(main.shows, 1)
  assert.equal(main.isVisible(), false)
  // only asking for it does
  windows.show()
  assert.equal(main.shows, 2)
})

test('windows: the same when it was the quick question that fell back on the main window (no core)', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const windows = freshWindows()
  windows.create(options({ origin: null }))
  assert.equal(made.length, 1) // no quick question window without the core
  const main = made[0]
  assert.deepEqual(main.loaded, ['file:///failed.html'])
  windows.quick()
  assert.equal(main.shows, 1)
  main.emit('close', { preventDefault() {} })
  t.mock.timers.tick(10000)
  assert.equal(main.shows, 1)
})

test('windows: when the app is ending, the timer shows nothing', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const windows = freshWindows()
  let quitting = false
  windows.create(options({ quitting: () => quitting }))
  quitting = true
  t.mock.timers.tick(3000)
  assert.equal(made[0].shows, 0)
})

// ---- main.js: what every page is denied, whatever window it is in

test('main: no page keeps its window from closing or from getting another page', () => {
  require('../src/main')
  assert.equal(app.listenerCount('web-contents-created'), 1)
  const contents = new EventEmitter()
  let handler = null
  contents.setWindowOpenHandler = (fn) => (handler = fn)
  app.emit('web-contents-created', {}, contents)

  // A page with a "leave this page?" question: Electron asks the app, and the app says: leave.
  assert.equal(contents.listenerCount('will-prevent-unload'), 1)
  let ignored = false
  contents.emit('will-prevent-unload', { preventDefault: () => (ignored = true) })
  assert.equal(ignored, true)

  // and, as before, no page inside the page and no new window
  let stopped = false
  contents.emit('will-attach-webview', { preventDefault: () => (stopped = true) })
  assert.equal(stopped, true)
  assert.deepEqual(handler(), { action: 'deny' })
})
