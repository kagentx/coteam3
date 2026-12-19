// The log file, tried with plain node: `node --test`.
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const os = require('os')
const path = require('path')

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'coteam3-log-test-'))
test.after(() => fs.rmSync(tmp, { recursive: true, force: true }))

const { log } = require('../src/log')
const lines = (file) => fs.readFileSync(file, 'utf8').split('\n').filter(Boolean)

test('log: one line each, in a folder made when needed, for its owner only', () => {
  const file = path.join(tmp, 'a', 'b', 'shell.log')
  process.env.COTEAM3_SHELL_LOG = file
  log('one')
  log('two\r\nthree')
  const got = lines(file)
  assert.equal(got.length, 2)
  assert.match(got[0], /^\d+ one$/)
  assert.match(got[1], /^\d+ two {2}three$/)
  assert.equal(fs.statSync(file).mode & 0o777, 0o600)
})

test('log: the folder taken away between two lines is made again, and no line is lost', () => {
  const file = path.join(tmp, 'c', 'shell.log')
  process.env.COTEAM3_SHELL_LOG = file
  log('before')
  fs.rmSync(path.dirname(file), { recursive: true })
  log('after')
  assert.deepEqual(lines(file).map((l) => l.replace(/^\d+ /, '')), ['after'])
})

test('log: another file named: its folder is made too', () => {
  const file = path.join(tmp, 'd', 'shell.log')
  process.env.COTEAM3_SHELL_LOG = file
  log('here')
  assert.equal(lines(file).length, 1)
})

test('log: nowhere to write is no error', () => {
  process.env.COTEAM3_SHELL_LOG = path.join(tmp, 'a', 'b', 'shell.log', 'under-a-file', 'shell.log')
  assert.doesNotThrow(() => log('lost'))
})
