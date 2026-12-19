// What the windows may load and where they may go: only the core's own page, on the port the core said.
// The one way out is Google's consent page, which opens in the person's browser and never in the app.
// `decide` uses nothing of Electron, so it can be tried with plain node.
const { fileURLToPath } = require('url')
const { log: write } = require('./log')

// The address of the core's page ('http://127.0.0.1:<port>') while the core runs, else null.
let trusted = null

exports.setOrigin = (origin) => {
  trusted = typeof origin === 'string' ? origin : null
}

// Is this address a page of the core. Compared as a whole origin, never by how the text starts:
// http://127.0.0.1:5000.evil.com/ starts the same and is somewhere else.
function own(u, origin) {
  return typeof origin === 'string' && u.protocol === 'http:' && u.origin === origin
}

// For the log: where a refused address pointed, without what came after the "?" (it may hold a secret).
function brief(url) {
  try {
    const u = new URL(url)
    return ((u.origin === 'null' ? u.protocol : u.origin) + u.pathname).slice(0, 200)
  } catch (_) {
    return String(url).split(/[?#]/)[0].slice(0, 200)
  }
}

// How much of what was refused is written down. A page decides how often it asks for something it may not
// have, and every line is written at once by the process the whole app hangs on: without a limit a page
// could fill the disk and hold the app up. So within one minute an address is written down once, and at
// most 20 addresses are; the rest is counted, and the count is one line when the next minute's first
// refusal comes. Both the session and the windows count here together.
const MINUTE = 60 * 1000
const MOST = 20
let clock = Date.now
let since = null // when the minute that is counted now began
let noted = [] // the addresses written down in it, at most MOST
let more = 0 // how many refusals in it were not written down

function note(say, url) {
  const now = clock()
  if (since === null || now - since >= MINUTE || now < since) {
    if (more > 0) say('refused: ' + more + ' more (not written down)')
    since = now
    noted = []
    more = 0
  }
  const where = brief(url)
  if (noted.length >= MOST || noted.includes(where)) {
    more++
    return
  }
  noted.push(where)
  say('refused: ' + where)
}

// For the tests only: forget what was counted, and take the time from `now` (without: from the real clock).
exports.reset = (now) => {
  clock = typeof now === 'function' ? now : Date.now
  since = null
  noted = []
  more = 0
}

// What happens when a window is about to go to an address.
//   'allow'         it goes there
//   'deny'          it stays where it is
//   'outside'       it stays, and the address opens in the person's browser
//   'close'         the quick question window asks to be put away
//   { open: peer }  the quick question window asks for the main window, on that colleague (null: on none)
exports.decide = (kind, origin, url) => {
  let u
  try {
    u = new URL(url)
  } catch (_) {
    return 'deny'
  }
  if (own(u, origin)) {
    if (kind === 'quick') {
      // The quick page has no way to close a window, so it goes to an address instead (quick.html).
      if (u.pathname === '/quick/close') return 'close'
      if (u.pathname === '/quick/open') {
        const peer = u.searchParams.get('peer')
        return { open: typeof peer === 'string' && peer.length > 0 && peer.length <= 200 ? peer : null }
      }
    }
    return 'allow'
  }
  if (kind === 'main' && typeof origin === 'string' && u.protocol === 'https:' && u.host === 'accounts.google.com') return 'outside'
  // Notion's consent page, when its owner connects Notion with their account: in the browser, as Google's.
  if (kind === 'main' && typeof origin === 'string' && u.protocol === 'https:' && u.host === 'mcp.notion.com' && u.pathname === '/authorize') return 'outside'
  // The product's own site (where one signs up for an invitation code, and where a newer app is): in the browser too.
  if (kind === 'main' && typeof origin === 'string' && u.protocol === 'https:' && (u.host === 'coteam3.com' || u.host === 'www.coteam3.com')) return 'outside'
  return 'deny'
}

// May the session ask for this address at all (pages, pictures, scripts, fetches: everything).
// `failedPath` is the file of the page that says the core did not start, or null.
function mayLoad(url, failedPath, packaged) {
  let u
  try {
    u = new URL(url)
  } catch (_) {
    return false
  }
  switch (u.protocol) {
    case 'http:':
    case 'https:':
      return typeof trusted === 'string' && u.origin === trusted
    case 'file:':
      // Only the page that says the core did not start. Compared as the file it names, not as the text of
      // the address: the same file is spelled "~" by one writer and "%7E" by another (so with [ ] ^ |), and
      // the app may sit in a folder with such a name. An address with a host or with an encoded "/" names
      // no file here and is refused.
      u.search = ''
      u.hash = ''
      try {
        return failedPath !== null && fileURLToPath(u) === failedPath
      } catch (_) {
        return false
      }
    case 'data:':
    case 'blob:':
    case 'about:':
      return true
    case 'devtools:':
    case 'chrome-extension:':
      return !packaged // the developer tools, which the built app does not have
    default:
      return false // ws: and wss: too: the core's page uses none
  }
}

// Set once, on the one session both windows use: nothing is asked for but the core's page, nothing is
// downloaded, no permission is given, and no proxy stands between the app and the core.
exports.lockDown = (session, failedUrl, packaged) => {
  let failedPath = null
  try {
    failedPath = fileURLToPath(failedUrl)
  } catch (_) {
    // not the address of a file: then no file is loaded at all
  }
  session.setPermissionRequestHandler((contents, permission, answer) => answer(false))
  session.setPermissionCheckHandler(() => false)
  session.webRequest.onBeforeRequest((details, answer) => {
    const ok = mayLoad(details.url, failedPath, packaged)
    if (!ok) note(write, details.url)
    answer({ cancel: !ok })
  })
  session.on('will-download', (event) => event.preventDefault())
  Promise.resolve(session.setProxy({ mode: 'direct' })).catch(() => {})
}

// Watch where one window's page tries to go. The core's address is read anew each time: it is known only
// after the core started, and forgotten when the core died.
// `outside` opens an address in the person's browser; only the tests give another than Electron's.
exports.guard = (contents, { kind, onClose, onOpen, log, outside }) => {
  const say = log || write
  const refuse = (event, url) => {
    event.preventDefault()
    note(say, url)
  }

  // The page itself goes somewhere, or is sent on to somewhere by a server.
  const top = (event) => {
    const what = exports.decide(kind, trusted, event.url)
    if (what === 'allow') return
    if (what === 'deny') return refuse(event, event.url)
    event.preventDefault()
    if (what === 'outside') {
      const open = outside || ((url) => require('electron').shell.openExternal(url))
      Promise.resolve()
        .then(() => open(event.url))
        .catch(() => {})
    } else if (what === 'close') {
      if (onClose) onClose()
    } else if (onOpen) {
      onOpen(what.open)
    }
  }

  // A frame inside the page: it may show the core's pages and nothing else, and it asks nothing of the app.
  const inner = (event) => {
    let u = null
    try {
      u = new URL(event.url)
    } catch (_) {
      // not an address: refused below
    }
    if (!u || !own(u, trusted)) refuse(event, event.url)
  }

  contents.on('will-navigate', top)
  contents.on('will-redirect', (event) => (event.isMainFrame === false ? inner(event) : top(event)))
  // This one is also sent for the page itself, which will-navigate has dealt with already.
  contents.on('will-frame-navigate', (event) => {
    if (event.isMainFrame) return
    inner(event)
  })
}
