// The Mac app of Co Team 3: a window, an icon in the menu bar and notifications.
//
// Everything the product does is done by the program behind it (the Python core, run.py), which this app
// starts and whose own page the window shows. This app adds what a page cannot do: it stays in the menu bar
// when the window is closed, shows there how many answers wait for their owner, tells them with a
// notification when a draft is ready or an answer came, and opens at login when they want that.
//
// The core picks a free port and prints the address; this app reads it. Every few seconds it asks the core
// /api/badge: how many wait, and what happened since last time.
//
// This file is the order things start in and what happens when the app or the core ends. No page can ask
// anything of this process: there is no channel to it.
const fs = require('fs')
const http = require('http')
const path = require('path')
const { pathToFileURL } = require('url')
const { app, globalShortcut, Notification, session } = require('electron')

const { log } = require('./log')
const core = require('./core')
const watch = require('./watch')
const guard = require('./guard')
const windows = require('./windows')
const tray = require('./tray')
const menu = require('./menu')
const words = require('./words')

const shellDir = path.resolve(__dirname, '..')
const preload = path.join(__dirname, 'preload.js')
const failed = path.join(__dirname, '..', 'pages', 'failed.html') // the page that says the core did not start
const failedUrl = pathToFileURL(failed).href
const icon = path.join(__dirname, '..', 'assets', 'tray.png')

let child = null // the core, for as long as it runs
let watching = null // the asking of /api/badge, for as long as the core runs
let quitting = false
let corePort = null // where the core's page is, for as long as it runs: it is told whether a notification showed
const notes = new Set() // notifications on the screen: one nobody holds on to cannot be clicked any more

// The keys that bring up the quick question window changed (its owner picks them on the page): the old
// ones are let go, the new ones taken. Not tried again until the core names other keys.
function onKey(key) {
  globalShortcut.unregisterAll()
  if (key === '') return log('quick question: no keys')
  const keys = watch.accelerator(key)
  if (!keys) return log('quick question: ' + key + ' (not known to this app)')
  let done = false
  try {
    done = globalShortcut.register(keys, () => windows.quick())
  } catch (_) {
    done = false
  }
  log('quick question: ' + key + ' (' + (done ? 'registered' : 'could not be registered: taken by another app?') + ')')
}

// The language its owner reads the app in, as the core said it (chosen on their account, else the window's).
function onLang(code) {
  if (!words.set(code)) return
  tray.relabel()
  windows.relabel()
  log('language: ' + code)
}

// How many answers wait for their owner changed.
function onNeed(need) {
  tray.setNeed(need)
  log('waiting for its owner: ' + need)
}

// Something happened that its owner is told of. Clicked, the notification opens the conversation it is about.
function onEvent({ title, body, peer }) {
  const about = typeof peer === 'string' ? peer : null
  if (about !== null) windows.setJump(about)
  // One line in the log for each: from whichever comes first of macOS showing it, refusing it, or 5 seconds.
  let said = false
  let timer = null
  const say = (how) => {
    if (said) return
    said = true
    clearTimeout(timer)
    log('notification: ' + title + ' / ' + body + ' (' + how + ')')
    // the core says it another way when macOS did not show it, and the page tells its owner how to switch them on
    tellCore({ shown: how === 'shown', title, body, app: appName() })
  }
  try {
    const note = new Notification({ title, body, silent: true })
    notes.add(note)
    if (notes.size > 50) notes.delete(notes.values().next().value) // the oldest goes
    note.on('show', () => say('shown'))
    note.on('failed', () => {
      say('not shown')
      notes.delete(note)
    })
    note.on('close', () => notes.delete(note))
    note.on('click', () => {
      notes.delete(note)
      if (about !== null) windows.show(about)
      else windows.show()
    })
    timer = setTimeout(() => say('not shown'), 5000)
    note.show()
  } catch (_) {
    say('not shown')
  }
}

// What this app is called in the system's notification settings: the built app's name, or, run from the repository,
// that of the app it runs as ("Co Team 3 Dev", scripts/devkit/devapp.sh; "Electron" when run as Electron itself).
function appName() {
  if (app.isPackaged) return 'Co Team 3'
  const bundle = process.execPath.split('/Contents/MacOS/')[0]
  return bundle.endsWith('.app') ? path.basename(bundle, '.app') : 'Electron'
}

// One thing the core is told (POST /api/notice-said). Whatever becomes of it, nothing waits for it.
function tellCore(what) {
  if (!corePort) return
  try {
    const data = Buffer.from(JSON.stringify(what))
    const req = http.request({ host: '127.0.0.1', port: corePort, path: '/api/notice-said', method: 'POST', agent: false, timeout: 5000,
      headers: { 'Content-Type': 'application/json', 'Content-Length': data.length, Connection: 'close' } })
    req.on('error', () => {})
    req.on('timeout', () => req.destroy())
    req.on('response', (r) => r.resume())
    req.end(data)
  } catch (_) {
    // not told: the next notification tells it
  }
}

// The core ended without the app having ended it. It is not started again: the window says that it is gone.
function coreGone() {
  child = null
  corePort = null
  if (quitting) return
  log('the core ended on its own')
  if (watching) watching.stop()
  watching = null
  globalShortcut.unregisterAll()
  guard.setOrigin(null)
  tray.setNeed(0)
  windows.gone()
}

function main() {
  // Where Chromium keeps its own files: one folder for the built app and for a run from the repository, so
  // that the two are one app to "is it running already". A run from the repository may name another.
  let dir = path.join(app.getPath('appData'), 'Co Team 3 Shell')
  if (!app.isPackaged && process.env.COTEAM3_SHELL_DATA) dir = process.env.COTEAM3_SHELL_DATA
  try {
    fs.mkdirSync(dir, { recursive: true }) // setPath refuses a folder that is not there
    app.setPath('userData', dir)
  } catch (err) {
    log('could not use the folder ' + dir + ': ' + err.message)
  }
  app.enableSandbox()

  // Opened a second time: the one that runs comes forward, and this one ends before it starts a core.
  if (!app.requestSingleInstanceLock()) {
    app.quit()
    return
  }

  // No page gets another page inside itself or a new window, whatever it asks for. And no page keeps its
  // window from closing or from being given another page: a page that asks to be asked first ("leave this
  // page?") could otherwise stop the app from ending and stay up after the core died.
  app.on('web-contents-created', (event, contents) => {
    contents.on('will-attach-webview', (e) => e.preventDefault())
    contents.on('will-prevent-unload', (e) => e.preventDefault())
    contents.setWindowOpenHandler(() => ({ action: 'deny' }))
  })

  app.on('second-instance', () => windows.show())
  app.on('before-quit', () => {
    quitting = true
  })
  app.on('window-all-closed', () => {}) // no window is no reason to end: the app stays in the menu bar
  app.on('activate', () => windows.show()) // its icon in the Dock was clicked, or a notification of its was
  app.on('will-quit', () => {
    globalShortcut.unregisterAll()
    if (child) {
      core.stop(child)
      child = null
      log('the app ended; so did the core')
    }
  })
  // However the app ends, the core does not stay behind. (And if the app is killed outright, the core
  // notices by itself: --with-parent.)
  process.on('exit', () => {
    if (child) core.stop(child)
  })

  app.whenReady().then(async () => {
    // until the core says which language its owner reads the app in: the Mac's own first one
    words.set(words.of((app.getPreferredSystemLanguages && app.getPreferredSystemLanguages()[0]) || app.getLocale()))
    menu.set(app.isPackaged)
    const ses = session.fromPartition('lat') // kept in memory only, and shared by both windows
    guard.lockDown(ses, failedUrl, app.isPackaged)

    let port = null
    try {
      const found = core.find({ packaged: app.isPackaged, resources: process.resourcesPath, shellDir, env: process.env })
      const started = core.start({ ...found, env: process.env, log })
      child = started.child // held at once, so that quitting during the wait ends it too
      port = await started.ready
      log("the core's page is on port " + port)
    } catch (err) {
      child = null
      if (!quitting) log('the core did not start: ' + err.message)
    }
    if (quitting) return

    const origin = port ? 'http://127.0.0.1:' + port : null
    guard.setOrigin(origin)
    windows.create({ origin, session: ses, preload, failed, quitting: () => quitting, log })
    try {
      tray.create({
        icon,
        onOpen: () => windows.show(),
        onQuick: () => windows.quick(),
        onQuit: () => app.quit(),
        packaged: app.isPackaged,
        log,
      })
    } catch (err) {
      log('no icon in the menu bar: ' + err.message)
    }
    if (port) {
      corePort = port
      watching = watch.start(port, { onKey, onNeed, onEvent, onLang })
      core.onExit(child, coreGone)
    }
  })
}

main()
