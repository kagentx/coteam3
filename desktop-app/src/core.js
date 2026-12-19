// The program behind the app (the Python core, run.py): where it and its Python are, starting it, reading
// from what it prints where its page is, noticing that it ended, and ending it.
// Nothing of Electron is used here, so all of it can be tried with plain node.
const fs = require('fs')
const path = require('path')
const readline = require('readline')
const childProcess = require('child_process')

// What is known about each core that was started: was it ended by the app, did it end, who wants to know.
const known = new WeakMap()

// The Pythons a Mac may have, looked at only by a run from the repository.
const ON_THIS_MAC = ['/opt/homebrew/bin/python3', '/usr/local/bin/python3', '/usr/bin/python3']

// Which Python runs the core, and where the core's code is.
// The built app uses only the Python it carries inside itself: the one a Mac happens to have may be too old,
// and /usr/bin/python3 on a Mac without Apple's developer tools is not a Python but a window that offers to
// install them. A run from the repository takes the one COTEAM3_PYTHON names, else the one staged in build/,
// else this Mac's; its core is always the repository itself.
exports.find = ({ packaged, resources, shellDir, env, exists = fs.existsSync }) => {
  if (packaged) {
    const python = path.join(resources, 'python', 'bin', 'python3')
    if (!exists(python)) throw new Error('no python3 in the app')
    return { python, coreDir: path.join(resources, 'core') }
  }
  const coreDir = path.resolve(shellDir, '..')
  if (env && env.COTEAM3_PYTHON) return { python: env.COTEAM3_PYTHON, coreDir } // while developing: try the core with another Python
  const staged = path.join(shellDir, 'build', 'python', 'bin', 'python3')
  const python = [staged, ...ON_THIS_MAC].find((p) => exists(p))
  if (!python) throw new Error('no python3 in the app, and none on this Mac')
  return { python, coreDir }
}

// The port in the line the core prints when its page is up ("… http://127.0.0.1:<port>/").
// null: this line is not that line. 0: it is, but what follows the colon is not a port.
exports.port = (line) => {
  const found = /http:\/\/127\.0\.0\.1:(\d*)/.exec(String(line))
  if (!found) return null
  const n = found[1].length > 0 && found[1].length <= 5 ? Number(found[1]) : 0
  return n >= 1 && n <= 65535 ? n : 0
}

// Start the core. Returns at once: the process (null when it could not even be started), and a promise of
// the port its page is on. The promise fails, with the reason as its message, after the process was killed.
exports.start = ({ python, coreDir, env, log, wait = 40000, spawn = childProcess.spawn }) => {
  const script = path.join(coreDir, 'run.py')
  log('starting the core: ' + python + ' ' + script)
  let child
  try {
    // -I: nothing of the person's own Python setup (PYTHONPATH, PYTHONHOME, packages in their home) reaches it.
    // -B: it writes no compiled files: beside the code is inside the app, and an app written into is no
    //     longer the app that was signed. What the core starts in turn is told the same (runner.server_args).
    // --with-parent: the core ends by itself when this app is gone without having ended it.
    // --keep-agent: the small agent program on this Mac is kept at this app's code, and is the core the window shows
    //     when it is there (one core for a computer: what is changed here shows in a browser too). See run.py.
    child = spawn(python, ['-I', '-B', script, '--no-open', '--port', '0', '--with-parent', '--keep-agent'], {
      env: { ...env, PYTHONDONTWRITEBYTECODE: '1' },
      stdio: ['ignore', 'pipe', 'inherit'],
    })
  } catch (err) {
    const ready = Promise.reject(new Error('could not start it: ' + err.message))
    ready.catch(() => {}) // whoever waits for it hears of it; nobody waiting is no error of its own
    return { child: null, ready }
  }
  const state = { stopped: false, ended: false, said: false, fn: null }
  known.set(child, state)
  child.once('exit', () => {
    state.ended = true
    tell(state)
  })

  const ready = new Promise((resolve, reject) => {
    let done = false
    let timer = null
    const fail = (why) => {
      if (done) return
      done = true
      clearTimeout(timer)
      exports.stop(child)
      reject(new Error(why))
    }
    child.once('error', (err) => fail('could not start it: ' + err.message))
    if (!child.stdout) return fail('no output from the core')
    const lines = readline.createInterface({ input: child.stdout })
    // This listener stays for as long as the core runs: a pipe nobody reads fills up and stops the core.
    lines.on('line', (line) => {
      if (done) return
      const port = exports.port(line)
      if (port === null) return
      if (port === 0) return fail('the core did not say where its page is')
      done = true
      clearTimeout(timer)
      resolve(port)
    })
    lines.on('close', () => fail('the core did not say where its page is'))
    timer = setTimeout(() => fail('the core did not say where its page is'), wait)
  })
  ready.catch(() => {})
  return { child, ready }
}

// Call fn once when the core ends on its own. Meant to be asked for after the port was read.
// A core the app ended itself (stop) never counts as having ended on its own.
exports.onExit = (child, fn) => {
  const state = child && known.get(child)
  if (!state) return
  state.fn = fn
  if (state.ended) setImmediate(() => tell(state)) // it ended before anybody asked to be told
}

function tell(state) {
  if (state.stopped || state.said || !state.ended || !state.fn) return
  state.said = true
  state.fn()
}

// End the core now, without waiting for it. First it is noted that the app did this, so that nobody is told
// "the core ended on its own".
exports.stop = (child) => {
  if (!child) return
  const state = known.get(child)
  if (state) state.stopped = true
  try {
    child.kill('SIGKILL')
  } catch (_) {
    // it is gone already
  }
}
