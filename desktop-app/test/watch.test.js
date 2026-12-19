// The asking of /api/badge, the checking of the answer and the words of notifications, tried without a
// screen: `node --test`. A small server of the test's own stands in for the core.
const test = require('node:test')
const assert = require('node:assert/strict')
const http = require('http')

const watch = require('../src/watch')

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// ---- words

test('words: the eight things a notification can say', () => {
  assert.deepEqual(watch.words({ kind: 'draft', who: '小王', unsure: 2 }), { title: '小王 问了你一个问题', body: '草稿已写好，有 2 处拿不准，等你确认' })
  assert.deepEqual(watch.words({ kind: 'draft', who: '小王', unsure: 0 }), { title: '小王 问了你一个问题', body: '草稿已写好，等你确认' })
  assert.deepEqual(watch.words({ kind: 'draft', who: '小王' }), { title: '小王 问了你一个问题', body: '草稿已写好，等你确认' })
  assert.deepEqual(watch.words({ kind: 'manual', who: '小王' }), { title: '小王 问了你一个问题', body: '这次没有写出草稿，要你自己回答' })
  // its owner asked to see one (the page's "try a notification")
  assert.deepEqual(watch.words({ kind: 'test' }), { title: 'Co Team 3', body: '通知能弹出来了。之后同事问你问题、草稿写好时，会这样提醒你。' })
  assert.deepEqual(watch.words({ kind: 'answer', who: '小王', answer: 'declined' }), { title: '小王 没有回答你的问题', body: '打开看看原因' })
  assert.deepEqual(watch.words({ kind: 'answer', who: '小王', answer: 'talk' }), { title: '小王 想和你当面聊', body: '你问的问题改成当面聊' })
  assert.deepEqual(watch.words({ kind: 'answer', who: '小王', answer: 'answered' }), { title: '小王 回答了你', body: '打开看看回答' })
  assert.deepEqual(watch.words({ kind: 'answer', who: '小王' }), { title: '小王 回答了你', body: '打开看看回答' })
  assert.deepEqual(watch.words({ kind: 'answer', who: '小王', answer: 'auto' }), { title: '小王 的 Agent 回答了你', body: '本人没看过，打开看看回答' })
  assert.deepEqual(watch.words({ kind: 'auto', who: '小王' }), { title: '已自动回答 小王', body: '没有经过你确认。打开可以查看或重新回答' })
  assert.equal(watch.words({ kind: 'auto' }).title, '已自动回答 同事')
})

test('words: without a name it is a colleague', () => {
  assert.equal(watch.words({ kind: 'manual' }).title, '同事 问了你一个问题')
  assert.equal(watch.words({ kind: 'manual', who: 7 }).title, '同事 问了你一个问题')
  assert.equal(watch.words({ kind: 'manual', who: '' }).title, '同事 问了你一个问题')
})

test('words: other kinds, no kind and no event say nothing', () => {
  assert.equal(watch.words({ kind: 'other', who: '小王' }), null)
  assert.equal(watch.words({ who: '小王' }), null)
  assert.equal(watch.words({ kind: 5 }), null)
  assert.equal(watch.words({}), null)
  assert.equal(watch.words(null), null)
  assert.equal(watch.words('draft'), null)
})

test('words: a long name is cut to 40 characters and control characters are removed', () => {
  const said = watch.words({ kind: 'manual', who: '王'.repeat(60) })
  assert.equal(said.title, '王'.repeat(40) + ' 问了你一个问题')
  assert.equal(watch.words({ kind: 'manual', who: 'a\nb\r\tc\u0000d\u2028e' }).title, 'abcde 问了你一个问题')
})

test('words: a count that is no count is not said', () => {
  assert.equal(watch.words({ kind: 'draft', who: 'A', unsure: -1 }).body, '草稿已写好，等你确认')
  assert.equal(watch.words({ kind: 'draft', who: 'A', unsure: '3' }).body, '草稿已写好，等你确认')
  assert.equal(watch.words({ kind: 'draft', who: 'A', unsure: 1.5 }).body, '草稿已写好，等你确认')
})

// ---- accelerator

test('accelerator: the three choices of the page, and nothing else', () => {
  assert.equal(watch.accelerator('alt+shift+space'), 'Alt+Shift+Space')
  assert.equal(watch.accelerator('ctrl+shift+space'), 'Control+Shift+Space')
  assert.equal(watch.accelerator('alt+shift+a'), 'Alt+Shift+A')
  assert.equal(watch.accelerator(''), null)
  assert.equal(watch.accelerator('cmd+q'), null)
  assert.equal(watch.accelerator('toString'), null)
  assert.equal(watch.accelerator(undefined), null)
})

// ---- clean

test('clean: an answer as the core gives it', () => {
  const answer = {
    stage: 'in',
    need: 3,
    quick_key: 'alt+shift+space',
    events: [{ id: 8, kind: 'draft', who: '小王', unsure: 1, peer: 'xiao-wang', extra: 'dropped' }],
    last: 8,
  }
  assert.deepEqual(watch.clean(answer, 5), {
    need: 3,
    quickKey: 'alt+shift+space',
    events: [{ unsure: 1, kind: 'draft', who: '小王', peer: 'xiao-wang' }],
    last: 8,
    lang: '',
  })
})

test('clean: the language its owner reads the app in, when the core says one it knows', () => {
  assert.equal(watch.clean({ lang: 'en' }, 0).lang, 'en')
  assert.equal(watch.clean({ lang: 'zh' }, 0).lang, 'zh')
  for (const bad of ['fr', '', 3, null, 'EN']) assert.equal(watch.clean({ lang: bad }, 0).lang, '')
})

test('words: in English once the core said its owner reads English, back in Chinese after', () => {
  const words = require('../src/words')
  assert.equal(words.set('en'), true)
  try {
    assert.deepEqual(watch.words({ kind: 'draft', who: 'Iris', unsure: 2 }), {
      title: 'Iris asked you a question',
      body: 'The draft is ready, with 2 things it is not sure about. It waits for you to confirm',
    })
    assert.deepEqual(watch.words({ kind: 'answer', who: 'Iris', answer: 'auto' }), {
      title: "Iris's agent answered you",
      body: "Iris hasn't seen it. Open it to read the answer",
    })
    assert.equal(watch.words({ kind: 'draft' }).title, 'A teammate asked you a question')
  } finally {
    words.set('zh')
  }
  assert.equal(watch.words({ kind: 'draft', who: '小王' }).title, '小王 问了你一个问题')
})

test('words: what macOS calls a language', () => {
  const words = require('../src/words')
  for (const [code, is] of [['zh-Hans-CN', 'zh'], ['zh-TW', 'zh'], ['en-US', 'en'], ['fr', 'en'], ['', 'en'], [undefined, 'en']]) assert.equal(words.of(code), is, code)
  assert.equal(words.set('fr'), false)
  assert.equal(words.now(), 'zh')
})

test('clean: what is no object is no answer', () => {
  for (const bad of [null, undefined, 3, 'x', true, []]) assert.equal(watch.clean(bad, 0), null)
})

test('clean: an empty answer keeps everything as it was', () => {
  assert.deepEqual(watch.clean({}, 7), { need: 0, quickKey: '', events: [], last: 7, lang: '' })
})

test('clean: a key the app does not know passes through', () => {
  assert.equal(watch.clean({ quick_key: 'cmd+shift+k' }, 0).quickKey, 'cmd+shift+k')
})

test('clean: a key of 40 characters passes, one of 41 makes it no answer, one that is no text is no key', () => {
  assert.equal(watch.clean({ quick_key: 'k'.repeat(40) }, 0).quickKey, 'k'.repeat(40))
  assert.equal(watch.clean({ quick_key: 'k'.repeat(41) }, 0), null)
  assert.equal(watch.clean({ quick_key: 5 }, 0).quickKey, '')
  assert.equal(watch.clean({ quick_key: null }, 0).quickKey, '')
})

test('clean: how many wait is a whole number from 0 to 9999', () => {
  assert.equal(watch.clean({ need: 1e12 }, 0).need, 9999)
  assert.equal(watch.clean({ need: Infinity }, 0).need, 9999)
  assert.equal(watch.clean({ need: -4 }, 0).need, 0)
  assert.equal(watch.clean({ need: 2.9 }, 0).need, 2)
  assert.equal(watch.clean({ need: '12' }, 0).need, 0)
  assert.equal(watch.clean({ need: NaN }, 0).need, 0)
})

test('clean: 50 events are all kept in order, 51 make it no answer', () => {
  const events = (n) => Array.from({ length: n }, (_, i) => ({ kind: 'manual', who: 'w' + i }))
  const got = watch.clean({ events: events(50) }, 0)
  assert.equal(got.events.length, 50)
  assert.deepEqual(got.events.map((e) => e.who), events(50).map((e) => e.who))
  assert.equal(watch.clean({ events: events(51) }, 0), null)
})

test('clean: events that are no list make it no answer; an entry that is no object is dropped', () => {
  assert.equal(watch.clean({ events: 'many' }, 0), null)
  assert.equal(watch.clean({ events: { 0: {} } }, 0), null)
  assert.deepEqual(watch.clean({ events: [null, 4, 'x', [], { kind: 'manual' }] }, 0).events, [{ unsure: 0, kind: 'manual' }])
})

test('clean: a long name is kept here and cut where it is said', () => {
  const who = '王'.repeat(300)
  const [event] = watch.clean({ events: [{ kind: 'manual', who }] }, 0).events
  assert.equal(event.who, who)
  assert.equal(watch.words(event).title, '王'.repeat(40) + ' 问了你一个问题')
})

test('clean: a colleague that is no text, or longer than 200 characters, is no colleague', () => {
  assert.equal('peer' in watch.clean({ events: [{ kind: 'manual', peer: 12 }] }, 0).events[0], false)
  assert.equal('peer' in watch.clean({ events: [{ kind: 'manual', peer: 'p'.repeat(201) }] }, 0).events[0], false)
  assert.equal(watch.clean({ events: [{ kind: 'manual', peer: 'p'.repeat(200) }] }, 0).events[0].peer, 'p'.repeat(200))
})

test('clean: fields of the wrong kind are left out; the count of unsure places is 0 to 999', () => {
  assert.deepEqual(watch.clean({ events: [{ kind: 1, who: {}, answer: [], unsure: 'x' }] }, 0).events, [{ unsure: 0 }])
  assert.equal(watch.clean({ events: [{ unsure: 999 }] }, 0).events[0].unsure, 999)
  assert.equal(watch.clean({ events: [{ unsure: 1000 }] }, 0).events[0].unsure, 0)
  assert.equal(watch.clean({ events: [{ unsure: -1 }] }, 0).events[0].unsure, 0)
})

test('clean: the number of the last event never goes back', () => {
  assert.equal(watch.clean({ last: 9 }, 9).last, 9)
  assert.equal(watch.clean({ last: 10 }, 9).last, 10)
  assert.equal(watch.clean({ last: 8 }, 9), null)
  assert.equal(watch.clean({ last: -1 }, 0), null)
  assert.equal(watch.clean({ last: 1.5 }, 0), null)
  assert.equal(watch.clean({ last: '10' }, 0), null)
  assert.equal(watch.clean({ last: null }, 0), null)
})

// ---- start

// A server that answers each request with the next of `answers` (the last one again and again) and keeps
// what it was asked. An answer is { status, body } or a function that deals with the request itself.
async function fakeCore(answers) {
  const asked = []
  const server = http.createServer((req, res) => {
    asked.push({ url: req.url, headers: req.headers, raw: req.rawHeaders })
    const answer = answers[Math.min(asked.length - 1, answers.length - 1)]
    if (typeof answer === 'function') return answer(req, res)
    res.writeHead(answer.status || 200, { 'Content-Type': 'application/json' })
    res.end(typeof answer.body === 'string' ? answer.body : JSON.stringify(answer.body))
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  return { server, asked, port: server.address().port, close: () => new Promise((resolve) => (server.closeAllConnections(), server.close(resolve))) }
}

async function until(fn, ms = 5000) {
  const end = Date.now() + ms
  while (!fn()) {
    if (Date.now() > end) throw new Error('waited too long')
    await sleep(5)
  }
}

// Watch the fake core and write down every callback in the order it came.
function watching(port) {
  const calls = []
  const w = watch.start(port, {
    onKey: (key) => calls.push(['key', key]),
    onNeed: (n) => calls.push(['need', n]),
    onEvent: (e) => calls.push(['event', e]),
    first: 10,
    every: 10,
  })
  return { calls, stop: () => w.stop() }
}

test('start: asks the core by its own name and without an Origin', async () => {
  const core = await fakeCore([{ body: { need: 0, events: [], last: 0, quick_key: '' } }])
  const w = watching(core.port)
  await until(() => core.asked.length >= 1)
  w.stop()
  await core.close()
  const { url, headers } = core.asked[0]
  assert.equal(url, '/api/badge?after=0')
  assert.equal(headers.host, '127.0.0.1:' + core.port)
  assert.equal('origin' in headers, false)
  assert.equal(headers.connection, 'close')
})

test('start: the first answer counts as a change; then only changes are told; the order is key, need, events', async () => {
  const core = await fakeCore([
    { body: { need: 0, events: [], last: 0, quick_key: 'alt+shift+space' } },
    { body: { need: 0, events: [], last: 0, quick_key: 'alt+shift+space' } },
    {
      body: {
        need: 2,
        quick_key: 'alt+shift+a',
        events: [
          { id: 1, kind: 'draft', who: '小王', unsure: 1, peer: 'xiao-wang' },
          { id: 2, kind: 'unknown', who: '小王' },
          { id: 3, kind: 'answer', who: '小李', answer: 'talk' },
          { id: 4, kind: 'auto', who: '小王', peer: 'xiao-wang' },
        ],
        last: 4,
      },
    },
    { body: { need: 2, events: [], last: 4, quick_key: 'alt+shift+a' } },
  ])
  const w = watching(core.port)
  await until(() => core.asked.length >= 6)
  w.stop()
  await core.close()
  assert.deepEqual(w.calls, [
    ['key', 'alt+shift+space'],
    ['need', 0],
    ['key', 'alt+shift+a'],
    ['need', 2],
    ['event', { title: '小王 问了你一个问题', body: '草稿已写好，有 1 处拿不准，等你确认', peer: 'xiao-wang' }],
    ['event', { title: '小李 想和你当面聊', body: '你问的问题改成当面聊', peer: undefined }],
    ['event', { title: '已自动回答 小王', body: '没有经过你确认。打开可以查看或重新回答', peer: 'xiao-wang' }],
  ])
  // what was seen is not asked for again
  assert.deepEqual(core.asked.slice(0, 5).map((a) => a.url), ['/api/badge?after=0', '/api/badge?after=0', '/api/badge?after=0', '/api/badge?after=4', '/api/badge?after=4'])
})

test('start: a first answer without keys and with nobody waiting is told too', async () => {
  const core = await fakeCore([{ body: { stage: 'login', need: 0, events: [], last: 0 } }])
  const w = watching(core.port)
  await until(() => core.asked.length >= 3)
  w.stop()
  await core.close()
  assert.deepEqual(w.calls, [['key', ''], ['need', 0]])
})

test('start: rounds that give nothing usable are skipped, nothing is told, and the asking goes on', async () => {
  const core = await fakeCore([
    { status: 500, body: { need: 9, events: [], last: 4, quick_key: 'alt+shift+a' } },
    { status: 403, body: 'no' },
    { body: 'this is not JSON' },
    { body: [1, 2] },
    { body: { need: 1, events: 'many', last: 4 } },
    { body: { need: 1, events: [], last: 4, quick_key: 'k'.repeat(41) } },
    (req, res) => {
      // more than a megabyte
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify({ need: 5, events: [], last: 4, pad: 'x'.repeat(1024 * 1024) }))
    },
    (req, res) => res.destroy(), // the connection breaks
    { body: { need: 1, events: [{ kind: 'manual', who: '小王' }], last: 4, quick_key: '' } },
  ])
  const w = watching(core.port)
  await until(() => core.asked.length >= 10)
  w.stop()
  await core.close()
  assert.deepEqual(w.calls.slice(0, 3), [['key', ''], ['need', 1], ['event', { title: '小王 问了你一个问题', body: '这次没有写出草稿，要你自己回答', peer: undefined }]])
  // every skipped round asked from the same place, and the good one moved it
  assert.deepEqual(core.asked.slice(0, 10).map((a) => a.url), [...Array(9).fill('/api/badge?after=0'), '/api/badge?after=4'])
})

test('start: an answer whose number goes back is skipped and the place is kept', async () => {
  const core = await fakeCore([
    { body: { need: 0, events: [], last: 6, quick_key: '' } },
    { body: { need: 4, events: [{ kind: 'manual' }], last: 2, quick_key: 'alt+shift+a' } },
  ])
  const w = watching(core.port)
  await until(() => core.asked.length >= 4)
  w.stop()
  await core.close()
  assert.deepEqual(w.calls, [['key', ''], ['need', 0]])
  assert.equal(core.asked[3].url, '/api/badge?after=6')
})

test('start: a callback that throws does not stop the asking', async () => {
  const core = await fakeCore([{ body: { need: 1, events: [{ kind: 'manual' }], last: 1, quick_key: '' } }])
  let events = 0
  const w = watch.start(core.port, {
    onKey: () => {
      throw new Error('key')
    },
    onNeed: () => {
      throw new Error('need')
    },
    onEvent: () => {
      events++
      throw new Error('event')
    },
    first: 10,
    every: 10,
  })
  await until(() => core.asked.length >= 3)
  w.stop()
  await core.close()
  assert.ok(events >= 1)
  assert.equal(core.asked[1].url, '/api/badge?after=1')
})

test('start: nothing listening is a skipped round too, and stop ends the asking', async () => {
  const core = await fakeCore([{ body: {} }])
  const port = core.port
  await core.close() // now nothing listens there
  const w = watching(port)
  await sleep(100)
  w.stop()
  assert.deepEqual(w.calls, [])

  const again = await fakeCore([{ body: { need: 0, events: [], last: 0 } }])
  const w2 = watching(again.port)
  await until(() => again.asked.length >= 2)
  w2.stop()
  const seen = again.asked.length
  await sleep(100)
  assert.ok(again.asked.length <= seen + 1) // at most the round that was under way
  await again.close()
})

test('start: waits a second before the first question and three between later ones', async () => {
  const core = await fakeCore([{ body: { need: 0, events: [], last: 0, quick_key: '' } }])
  const at = []
  const began = Date.now()
  const w = watch.start(core.port, { onKey: () => {}, onNeed: () => at.push(Date.now() - began), onEvent: () => {} })
  await until(() => core.asked.length >= 2, 6000)
  const second = Date.now() - began
  w.stop()
  await core.close()
  assert.ok(at[0] >= 950 && at[0] < 2500, 'first answer after about 1 s, was ' + at[0])
  assert.ok(second >= 3900 && second < 5500, 'second question about 3 s after the first, was ' + second)
})

test('start: what the core held before the app started is not told again; what comes after is', async () => {
  const core = await fakeCore([
    { body: { need: 0, events: [{ id: 7, kind: 'test' }], last: 7, quick_key: '' } }, // from before this app started
    { body: { need: 1, events: [{ id: 8, kind: 'manual', who: '小王', peer: 'xiao' }], last: 8, quick_key: '' } },
    { body: { need: 1, events: [], last: 8, quick_key: '' } },
  ])
  const w = watching(core.port)
  await until(() => core.asked.length >= 3)
  w.stop()
  await core.close()
  assert.deepEqual(w.calls.filter((c) => c[0] === 'event'), [['event', { title: '小王 问了你一个问题', body: '这次没有写出草稿，要你自己回答', peer: 'xiao' }]])
  assert.equal(core.asked[1].url, '/api/badge?after=7')
})
