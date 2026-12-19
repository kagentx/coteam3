// Finding, starting and ending the core, tried without a screen: `node --test`.
// The Python that runs test/fake_core.py and the real run.py is COTEAM3_PYTHON, else `python3`.
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const os = require('os')
const path = require('path')
const { spawn } = require('child_process')

const core = require('../src/core')

const PYTHON = process.env.COTEAM3_PYTHON || 'python3'
const REPO = path.resolve(__dirname, '..', '..')

// A folder that looks like a core to core.start: fake_core.py under the name run.py.
const fakeDir = fs.mkdtempSync(path.join(os.tmpdir(), 'coteam3-fake-core-'))
fs.copyFileSync(path.join(__dirname, 'fake_core.py'), path.join(fakeDir, 'run.py'))
test.after(() => fs.rmSync(fakeDir, { recursive: true, force: true }))

const started = [] // every process a test started, ended when the tests are over whatever happened
test.after(() => started.forEach((child) => core.stop(child)))

function fake(how, more = {}) {
  const lines = []
  const got = core.start({
    python: PYTHON,
    coreDir: fakeDir,
    env: { ...process.env, FAKE_CORE: how, ...(more.env || {}) },
    log: (line) => lines.push(line),
    ...(more.wait ? { wait: more.wait } : {}),
  })
  if (got.child) started.push(got.child)
  return { ...got, lines }
}

const ended = (child) => new Promise((resolve) => (child.exitCode !== null || child.signalCode !== null ? resolve() : child.once('exit', () => resolve())))
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function running(pid) {
  try {
    process.kill(pid, 0)
    return true
  } catch (_) {
    return false
  }
}

// ---- find

test('find: the built app uses the Python inside itself and ignores COTEAM3_PYTHON', () => {
  const asked = []
  const got = core.find({
    packaged: true,
    resources: '/App/Contents/Resources',
    shellDir: '/somewhere/desktop-app',
    env: { COTEAM3_PYTHON: '/other/python3' },
    exists: (p) => (asked.push(p), true),
  })
  assert.deepEqual(got, { python: '/App/Contents/Resources/python/bin/python3', coreDir: '/App/Contents/Resources/core' })
  assert.deepEqual(asked, ['/App/Contents/Resources/python/bin/python3'])
})

test('find: the built app without a Python inside fails, and looks at no other Python', () => {
  const asked = []
  assert.throws(
    () => core.find({ packaged: true, resources: '/App/Contents/Resources', shellDir: '/x/desktop-app', env: {}, exists: (p) => (asked.push(p), p.startsWith('/usr/')) }),
    { message: 'no python3 in the app' },
  )
  assert.deepEqual(asked, ['/App/Contents/Resources/python/bin/python3'])
})

test('find: from the repository, COTEAM3_PYTHON comes first and the core is the repository', () => {
  const got = core.find({ packaged: false, resources: '/unused', shellDir: '/repo/desktop-app', env: { COTEAM3_PYTHON: '/other/python3' }, exists: () => true })
  assert.deepEqual(got, { python: '/other/python3', coreDir: '/repo' })
})

test('find: from the repository, the staged Python, then this Mac\'s, in order', () => {
  const find = (there) => core.find({ packaged: false, resources: '/unused', shellDir: '/repo/desktop-app', env: {}, exists: (p) => there.includes(p) }).python
  const all = ['/repo/desktop-app/build/python/bin/python3', '/opt/homebrew/bin/python3', '/usr/local/bin/python3', '/usr/bin/python3']
  assert.equal(find(all), all[0])
  assert.equal(find(all.slice(1)), all[1])
  assert.equal(find(all.slice(2)), all[2])
  assert.equal(find(all.slice(3)), all[3])
})

test('find: from the repository with no Python anywhere', () => {
  assert.throws(() => core.find({ packaged: false, resources: '/unused', shellDir: '/repo/desktop-app', env: {}, exists: () => false }), {
    message: 'no python3 in the app, and none on this Mac',
  })
})

test('find: the Tauri app\'s build folder is never looked into', () => {
  const asked = []
  try {
    core.find({ packaged: false, resources: '/unused', shellDir: '/repo/desktop-app', env: {}, exists: (p) => (asked.push(p), false) })
  } catch (_) {
    // expected
  }
  assert.equal(asked.some((p) => p.startsWith('/repo/desktop/')), false)
})

// ---- port

test('port: the line the core prints', () => {
  assert.equal(core.port('Co Team 3 is running: http://127.0.0.1:54321/'), 54321)
  assert.equal(core.port('http://127.0.0.1:1'), 1)
  assert.equal(core.port('http://127.0.0.1:65535/'), 65535)
})

test('port: other lines are not that line', () => {
  assert.equal(core.port(''), null)
  assert.equal(core.port('getting ready'), null)
  assert.equal(core.port('http://localhost:8765/'), null)
  assert.equal(core.port('https://127.0.0.1:8765/'), null)
})

test('port: that line with a bad number', () => {
  assert.equal(core.port('http://127.0.0.1:0/'), 0)
  assert.equal(core.port('http://127.0.0.1:/'), 0)
  assert.equal(core.port('http://127.0.0.1:65536/'), 0)
  assert.equal(core.port('http://127.0.0.1:99999999999999999999/'), 0)
  assert.equal(core.port('http://127.0.0.1:abc'), 0)
})

// ---- start

test('start: reads the port, logs how it started the core, and stop ends it', async () => {
  const { child, ready, lines } = fake('good', { env: { FAKE_PORT: '40123' } })
  assert.equal(await ready, 40123)
  assert.deepEqual(lines, ['starting the core: ' + PYTHON + ' ' + path.join(fakeDir, 'run.py')])
  assert.equal(running(child.pid), true)
  core.stop(child)
  await ended(child)
  assert.equal(child.signalCode, 'SIGKILL')
})

test('start: the command line, the two switches and the environment of the core', async () => {
  const lines = []
  const got = core.start({ python: PYTHON, coreDir: fakeDir, env: { ...process.env, FAKE_CORE: 'args', COTEAM3_DATA: '/kept/as/it/is', PYTHONDONTWRITEBYTECODE: '' }, log: (l) => lines.push(l) })
  started.push(got.child)
  const told = await new Promise((resolve) => {
    let all = ''
    got.child.stdout.on('data', (part) => {
      all += part
      if (all.includes('\n')) resolve(JSON.parse(all.split('\n')[0]))
    })
  })
  assert.deepEqual(told.argv, ['--no-open', '--port', '0', '--with-parent', '--keep-agent'])
  assert.deepEqual(told.flags, [1, 1]) // -I and -B
  assert.equal(told.env, '1')
  assert.equal(told.kept, '/kept/as/it/is')
  assert.equal(await got.ready, 54321)
  core.stop(got.child)
})

test('start: lines before the address are passed over', async () => {
  const { child, ready } = fake('noise')
  assert.equal(await ready, 54321)
  core.stop(child)
})

test('start: a core that says nothing is killed after the wait', async () => {
  const { child, ready } = fake('silent', { wait: 400 })
  await assert.rejects(ready, { message: 'the core did not say where its page is' })
  await ended(child)
  assert.equal(child.signalCode, 'SIGKILL')
})

test('start: a core that closes its output without the address is killed', async () => {
  const { child, ready } = fake('closed')
  await assert.rejects(ready, { message: 'the core did not say where its page is' })
  await ended(child)
  assert.equal(child.signalCode, 'SIGKILL')
})

test('start: port 0 and a number that is no port are failures', async () => {
  for (const how of ['zero', 'big']) {
    const { child, ready } = fake(how)
    await assert.rejects(ready, { message: 'the core did not say where its page is' })
    await ended(child)
    assert.equal(child.signalCode, 'SIGKILL')
  }
})

test('start: a Python that is not there', async () => {
  const lines = []
  const { ready } = core.start({ python: '/nonexistent/python3', coreDir: fakeDir, env: process.env, log: (l) => lines.push(l) })
  await assert.rejects(ready, (err) => /^could not start it: .*ENOENT/.test(err.message))
  assert.equal(lines.length, 1)
})

test('start: a start that throws gives no process and the same kind of reason', async () => {
  const { child, ready } = core.start({ python: 'py\0thon', coreDir: fakeDir, env: process.env, log: () => {} })
  assert.equal(child, null)
  await assert.rejects(ready, (err) => err.message.startsWith('could not start it: '))
})

test('start: a process without output', async () => {
  let killed = null
  const stub = { stdout: null, once() {}, kill: (how) => (killed = how) }
  const { child, ready } = core.start({ python: PYTHON, coreDir: fakeDir, env: {}, log: () => {}, spawn: () => stub })
  assert.equal(child, stub)
  await assert.rejects(ready, { message: 'no output from the core' })
  assert.equal(killed, 'SIGKILL')
})

test('start: what the core prints after the address is still read, so the core is never held up', async () => {
  const { child, ready } = fake('flood')
  assert.equal(await ready, 54321)
  let told = 0
  core.onExit(child, () => told++)
  // a megabyte is far more than a pipe holds: it ends with 0 only if somebody read all of it
  let late = null
  await Promise.race([ended(child), new Promise((resolve) => (late = setTimeout(resolve, 15000)))])
  clearTimeout(late)
  assert.equal(child.exitCode, 0)
  await sleep(20)
  assert.equal(told, 1)
})

// ---- onExit and stop

test('onExit: told once when the core ends by itself', async () => {
  const { child, ready } = fake('leave')
  await ready
  let told = 0
  core.onExit(child, () => told++)
  await ended(child)
  await sleep(50)
  assert.equal(told, 1)
  core.stop(child) // ending it once more changes nothing
  await sleep(20)
  assert.equal(told, 1)
})

test('onExit: told also when the core had ended before anybody asked', async () => {
  const { child, ready } = fake('leave')
  await ready
  await ended(child)
  let told = 0
  core.onExit(child, () => told++)
  await sleep(50)
  assert.equal(told, 1)
})

test('onExit: not told when the app ended the core', async () => {
  const { child, ready } = fake('good')
  await ready
  let told = 0
  core.onExit(child, () => told++)
  core.stop(child)
  await ended(child)
  await sleep(50)
  assert.equal(told, 0)
})

test('stop: nothing to end is no error', () => {
  core.stop(null)
  core.stop(undefined)
  core.onExit(null, () => {})
})

// ---- the real core

test('the real core ends by itself when what started it is gone', { timeout: 60000 }, async (t) => {
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'coteam3-core-test-'))
  t.after(() => fs.rmSync(data, { recursive: true, force: true }))
  // A node process of its own starts the core the way the app does and says the core's process number.
  const script = `
    const core = require(${JSON.stringify(path.join(__dirname, '..', 'src', 'core.js'))})
    const { child, ready } = core.start({ python: ${JSON.stringify(PYTHON)}, coreDir: ${JSON.stringify(REPO)}, env: process.env, log: () => {} })
    ready.then((port) => console.log(JSON.stringify({ pid: child.pid, port })), (err) => { console.log(JSON.stringify({ why: err.message })) })
    setInterval(() => {}, 1000)
  `
  // COTEAM3_DATA: nothing of the person's own data is touched. COTEAM3_KEYCHAIN=0: nor their keychain.
  // COTEAM3_AGENT=0: nor the small agent program on this Mac (--keep-agent would put this code in its place).
  // COTEAM3_RELAY: an address nothing listens on, so that nothing leaves this computer.
  const parent = spawn(process.execPath, ['-e', script], {
    env: { ...process.env, COTEAM3_DATA: data, COTEAM3_KEYCHAIN: '0', COTEAM3_AGENT: '0', COTEAM3_RELAY: 'http://127.0.0.1:9' },
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  t.after(() => parent.kill('SIGKILL'))
  const told = await new Promise((resolve, reject) => {
    let all = ''
    parent.stdout.on('data', (part) => {
      all += part
      if (all.includes('\n')) resolve(JSON.parse(all.split('\n')[0]))
    })
    parent.once('exit', () => reject(new Error('the process that starts the core ended early')))
  })
  assert.equal(told.why, undefined)
  assert.ok(told.port > 0)
  t.after(() => {
    if (running(told.pid)) process.kill(told.pid, 'SIGKILL')
  })
  assert.equal(running(told.pid), true)

  parent.kill('SIGKILL') // the app is gone without having ended the core
  const until = Date.now() + 5000
  while (running(told.pid) && Date.now() < until) await sleep(100)
  assert.equal(running(told.pid), false, 'the core is still running 5 seconds after its parent was killed')
})
