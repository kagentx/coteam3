// The two windows: the main one, which shows the core's page, and the small quick question one.
// Until create() was called, everything else here does nothing: the Dock icon, the menu bar icon and a
// second start of the app can all ask for the window before there is one.
const { app, BrowserWindow, Menu } = require('electron')
const guard = require('./guard')
const words = require('./words')
const { t } = words

// Where the window's three buttons are. The page's top row is 52 high and leaves 82 at the left for them
// (static/index.html, --bar): their middle is to be at 26 down and they are to end left of 82.
// A starting value, to be tuned on the screen.
const LIGHTS = { x: 19, y: 19 }

// How long after a notification opening the window still goes to the conversation it was about.
const JUMP_FOR = 120 * 1000

let made = false
let mainWin = null
let quickWin = null
let origin = null // the address of the core's page, null when the core did not start or died
let failed = null // the file of the page that says so
// that page in the language its owner reads the app in (it shows the English part for #en)
const failedIn = () => (words.now() === 'en' ? { hash: 'en' } : undefined)
let jump = null // whom the last notification was about, and when: { peer, at }
let shown = false // the main window was put on the screen once, by its first page or by someone asking for it
let late = null // the timer that shows the main window when its first page takes too long

const alive = (win) => !!win && !win.isDestroyed()

// The main window is on the screen for the first time: from now on only its owner brings it back. Without
// this, a window asked for early and closed again would come back by itself when the timer runs out.
function markShown() {
  shown = true
  clearTimeout(late)
  late = null
}

// What every window's page is and is not allowed: it is a web page and nothing more.
function prefs(session, preload) {
  const p = {
    session,
    contextIsolation: true,
    sandbox: true,
    webSecurity: true,
    nodeIntegration: false,
    nodeIntegrationInSubFrames: false,
    nodeIntegrationInWorker: false,
    webviewTag: false,
    navigateOnDragDrop: false,
    spellcheck: false,
    devTools: !app.isPackaged,
  }
  if (preload) p.preload = preload
  return p
}

// Tell the page something by calling one of its three functions. Only the core's own page is told.
function tell(win, code) {
  if (!alive(win) || !origin) return
  try {
    if (new URL(win.webContents.getURL()).origin !== origin) return
  } catch (_) {
    return
  }
  win.webContents.executeJavaScript(code).catch(() => {})
}

// The menu under the other mouse button: only where there is text to take or a field to put text into.
function textMenu(win) {
  win.webContents.on('context-menu', (event, params) => {
    const template = []
    if (params.isEditable) template.push({ role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' })
    else if (params.selectionText) template.push({ role: 'copy' }, { role: 'selectAll' })
    if (template.length) Menu.buildFromTemplate(template).popup({ window: win })
  })
}

function open(peer) {
  tell(mainWin, 'window.latOpen && window.latOpen(' + JSON.stringify(peer) + ')')
}

exports.create = ({ origin: page, session, preload, failed: failedPage, quitting, log }) => {
  if (made) return
  made = true
  origin = typeof page === 'string' ? page : null
  failed = failedPage

  mainWin = new BrowserWindow({
    title: 'Co Team 3',
    width: 1180,
    height: 800,
    minWidth: 940, // three panes: narrower than this, the conversation in the middle has no room
    minHeight: 600,
    useContentSize: true,
    show: false,
    // No title bar: the three panes go up to the top edge and the window's three buttons sit in the corner
    // of the sidebar. The page says by which of its rows the window is moved; the app sets nothing for that.
    titleBarStyle: 'hidden',
    trafficLightPosition: LIGHTS,
    webPreferences: prefs(session, preload),
  })
  guard.guard(mainWin.webContents, { kind: 'main', log })
  textMenu(mainWin)

  // Shown when the page has something to show, so that no white window flashes; but shown in any case,
  // so that there is never an app without a window.
  const first = () => {
    if (shown) return
    markShown()
    if (alive(mainWin) && !quitting()) mainWin.show()
  }
  late = setTimeout(first, 3000)
  mainWin.once('ready-to-show', first)
  mainWin.webContents.once('did-fail-load', first)

  mainWin.on('close', (event) => {
    if (quitting()) return
    event.preventDefault() // closing the window leaves the app in the menu bar, still looking for questions
    if (mainWin.isFullScreen()) {
      // a window over the whole screen leaves a black screen behind when hidden: first back to a window
      mainWin.once('leave-full-screen', () => mainWin.hide())
      mainWin.setFullScreen(false)
    } else {
      mainWin.hide()
    }
  })

  // Over the whole screen the three buttons are gone: the page takes back the room it left for them.
  const full = () => {
    if (alive(mainWin)) tell(mainWin, 'window.latFull && window.latFull(' + (mainWin.isFullScreen() ? 'true' : 'false') + ')')
  }
  mainWin.on('enter-full-screen', full)
  mainWin.on('leave-full-screen', full)
  mainWin.webContents.on('did-finish-load', full)

  // the page is told the app's own version: it says when the relay has a newer Mac app (the core updates by itself)
  const shell = typeof app.getVersion === 'function' ? app.getVersion() : ''
  if (origin) mainWin.loadURL(origin + '/' + (shell ? '?shell=' + encodeURIComponent(shell) : '')).catch(() => {})
  else mainWin.loadFile(failed, failedIn()).catch(() => {}) // a page that says the core did not start

  if (!origin) return

  // The quick question window: made now, shown when asked for. It gets nothing from the app (no preload).
  // Its page (the core's /quick) has no way to close a window, so it goes to an address instead, which is
  // caught in guard.js: /quick/close puts the window away, /quick/open?peer=… brings up the main window on
  // that colleague.
  quickWin = new BrowserWindow({
    title: t('快捷提问'),
    width: 600,
    height: 290,
    useContentSize: true,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    center: true,
    show: false,
    titleBarStyle: 'hidden',
    webPreferences: prefs(session, null),
  })
  guard.guard(quickWin.webContents, {
    kind: 'quick',
    log,
    onClose: () => exports.putAway(),
    onOpen: (peer) => {
      if (typeof peer === 'string') exports.setJump(peer)
      if (alive(quickWin)) quickWin.hide()
      exports.show()
    },
  })
  textMenu(quickWin)
  quickWin.on('close', (event) => {
    if (quitting()) return
    event.preventDefault()
    exports.putAway()
  })
  quickWin.on('blur', () => {
    if (!alive(quickWin)) return
    if (!app.isPackaged && quickWin.webContents.isDevToolsOpened()) return // looking into it while developing
    quickWin.hide() // its owner went on to something else: it does not stay in the way
  })
  quickWin.loadURL(origin + '/quick').catch(() => {})
}

// Bring the main window to the front. With a colleague named (a notification about them was clicked): on
// their conversation. Without: right after a notification, on the conversation that one was about.
// Never give this function to an event as its listener: what the event hands over is not a colleague.
exports.show = (peer) => {
  if (!made || !alive(mainWin)) return
  markShown() // asked for before its first page was ready: it is not shown a second time for that page
  mainWin.show()
  if (mainWin.isMinimized()) mainWin.restore()
  mainWin.focus()
  if (typeof peer === 'string') {
    jump = null
    return open(peer)
  }
  const last = jump
  jump = null
  if (last && Date.now() - last.at < JUMP_FOR) open(last.peer)
}

// The quick question window: a small one in the middle of the screen, above everything, brought up by keys
// pressed anywhere on the computer (or from the menu bar). Asked for again while it is up: it goes away.
exports.quick = () => {
  if (!made) return
  if (!alive(quickWin)) return exports.show()
  if (quickWin.isVisible() && quickWin.isFocused()) return exports.putAway()
  quickWin.center()
  quickWin.show()
  quickWin.focus()
  tell(quickWin, 'window.latQuick && window.latQuick()') // the colleagues as they are now, the cursor in the box
}

// The quick question window goes away. With the main window not on the screen either, the app steps back,
// so that what its owner was working in has the keyboard again.
exports.putAway = () => {
  if (!made) return
  if (alive(quickWin)) quickWin.hide()
  if (!alive(mainWin) || !mainWin.isVisible()) app.hide()
}

// Remember whom a notification was about: opening the window soon after goes to that conversation.
// Its owner chose another language: the quick question window's title in it.
exports.relabel = () => {
  if (alive(quickWin)) quickWin.setTitle(t('快捷提问'))
}

exports.setJump = (peer) => {
  if (!made || typeof peer !== 'string') return
  jump = { peer, at: Date.now() }
}

// The core died: its pages are gone. The main window says so; the quick question window is no more.
exports.gone = () => {
  if (!made) return
  origin = null
  jump = null
  if (alive(quickWin)) quickWin.destroy()
  quickWin = null
  if (alive(mainWin)) mainWin.loadFile(failed, failedIn()).catch(() => {})
}
