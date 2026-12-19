// Every few seconds the app asks the core /api/badge: how many answers wait for their owner, which keys bring
// up the quick question window, and what happened since last time. Here: the asking, the checking of what
// came back, and the words of a notification. Nothing of Electron is used here.
const http = require('http')
const { t } = require('./words')

const MOST = 1024 * 1024 // an answer longer than this is not the core's
const EVENTS = 50 // the core keeps no more than this many (app.py: self._events[-50:])

// The keys its owner can pick on the page (app.py, QUICK_KEYS), in the spelling Electron registers them by.
// A new choice there needs a line here.
const KEYS = {
  'alt+shift+space': 'Alt+Shift+Space',
  'ctrl+shift+space': 'Control+Shift+Space',
  'alt+shift+a': 'Alt+Shift+A',
}

exports.accelerator = (key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(KEYS, key) ? KEYS[key] : null)

// A colleague's name as a notification shows it: no control characters, and not longer than a name is.
function name(who) {
  if (typeof who !== 'string') return t('同事')
  const clean = Array.from(who.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g, '')).slice(0, 40).join('').trim()
  return clean || t('同事')
}

// What a notification says for something the core tells of. Who it is about is said; what was asked is not:
// a notification is seen by whoever sees the screen. null: nothing to tell its owner.
exports.words = (event) => {
  if (!event || typeof event !== 'object') return null
  const who = name(event.who)
  const unsure = Number.isInteger(event.unsure) && event.unsure > 0 ? event.unsure : 0
  switch (event.kind) {
    case 'draft':
      return { title: t('{who} 问了你一个问题', { who }), body: unsure > 0 ? t('草稿已写好，有 {n} 处拿不准，等你确认', { n: unsure }) : t('草稿已写好，等你确认') }
    case 'manual':
      return { title: t('{who} 问了你一个问题', { who }), body: t('这次没有写出草稿，要你自己回答') }
    case 'answer':
      if (event.answer === 'declined') return { title: t('{who} 没有回答你的问题', { who }), body: t('打开看看原因') }
      if (event.answer === 'talk') return { title: t('{who} 想和你当面聊', { who }), body: t('你问的问题改成当面聊') }
      // their agent sent its draft without them: said, so that the answer is not taken for one they looked at
      if (event.answer === 'auto') return { title: t('{who} 的 Agent 回答了你', { who }), body: t('本人没看过，打开看看回答', { who }) }
      return { title: t('{who} 回答了你', { who }), body: t('打开看看回答') }
    case 'auto': // my agent answered this colleague without me: I switched the confirming off
      return { title: t('已自动回答 {who}', { who }), body: t('没有经过你确认。打开可以查看或重新回答') }
    case 'test': // its owner asked for one ("try a notification"), to see that they show
      return { title: 'Co Team 3', body: t('通知能弹出来了。之后同事问你问题、草稿写好时，会这样提醒你。') }
    default:
      return null
  }
}

function whole(value, most) {
  return Number.isInteger(value) && value >= 0 && value <= most ? value : 0
}

// What the core answered, with only what the app uses and only in the shapes it expects.
// null: this is not an answer the core gives; the round is skipped.
exports.clean = (answer, after) => {
  if (!answer || typeof answer !== 'object' || Array.isArray(answer)) return null

  let need = 0
  if (typeof answer.need === 'number' && !Number.isNaN(answer.need)) need = Math.min(9999, Math.max(0, Math.floor(answer.need)))

  let quickKey = ''
  if (typeof answer.quick_key === 'string') {
    if (answer.quick_key.length > 40) return null
    quickKey = answer.quick_key
  }

  const events = []
  if (answer.events !== undefined) {
    if (!Array.isArray(answer.events) || answer.events.length > EVENTS) return null
    for (const e of answer.events) {
      if (!e || typeof e !== 'object' || Array.isArray(e)) continue
      const one = { unsure: whole(e.unsure, 999) }
      for (const field of ['kind', 'who', 'answer']) if (typeof e[field] === 'string') one[field] = e[field]
      if (typeof e.peer === 'string' && e.peer.length <= 200) one.peer = e.peer
      events.push(one)
    }
  }

  // the language its owner reads the app in: '' while the core does not say (an older one)
  const lang = answer.lang === 'zh' || answer.lang === 'en' ? answer.lang : ''

  let last = after
  if (answer.last !== undefined) {
    if (!Number.isSafeInteger(answer.last) || answer.last < 0 || answer.last < after) return null
    last = answer.last
  }
  return { need, quickKey, events, last, lang }
}

// One question to the core. -> what it said as JSON, or null when this round gave nothing usable.
// `hold` is given the request, so that stopping the watch can end a round that is under way.
function ask(port, after, hold) {
  return new Promise((resolve) => {
    let done = false
    const end = (value) => {
      if (done) return
      done = true
      resolve(value)
    }
    // The core serves only requests that name it as 127.0.0.1:<port> (server.py), which is what node sends
    // for this host and port; no Origin is sent, as for a command on this computer.
    const req = http.get(
      { host: '127.0.0.1', port, path: '/api/badge?after=' + after, agent: false, timeout: 5000, headers: { Connection: 'close' } },
      (res) => {
        if (res.statusCode !== 200) {
          res.resume()
          return end(null)
        }
        const parts = []
        let size = 0
        res.on('data', (part) => {
          size += part.length
          if (size > MOST) {
            req.destroy()
            return end(null)
          }
          parts.push(part)
        })
        res.on('end', () => {
          try {
            end(JSON.parse(Buffer.concat(parts).toString('utf8')))
          } catch (_) {
            end(null)
          }
        })
        res.on('error', () => end(null))
        res.on('close', () => end(null)) // cut off before its end
      },
    )
    req.on('timeout', () => req.destroy())
    req.on('error', () => end(null))
    req.on('close', () => end(null))
    hold(req)
  })
}

// Ask again and again until stop(). The first answer is waited for a second at a time, later ones three.
// `first` and `every` are those two waits in milliseconds; only the tests give others.
exports.start = (port, { onKey, onNeed, onEvent, onLang, first = 1000, every = 3000 }) => {
  let after = 0
  let told = false // the first answer only says where things are: what happened before this app started is not told
  let key = null // null: no answer yet, so the first one always counts as a change
  let need = null
  let stopped = false
  let timer = null
  let asking = null

  // What a callback does wrong is not to stop the asking.
  const call = (fn, value) => {
    try {
      if (fn) fn(value)
    } catch (_) {
      // go on
    }
  }

  const round = async () => {
    const got = exports.clean(await ask(port, after, (req) => { asking = req }), after)
    asking = null
    if (stopped) return
    if (got) {
      // its owner picks the keys on the page ("我的 Agent"); the core says which
      if (key !== got.quickKey) {
        key = got.quickKey
        call(onKey, key)
      }
      // before the words of what happened below: a notification is in the language chosen just now
      if (got.lang) call(onLang, got.lang)
      if (need !== got.need) {
        need = got.need
        call(onNeed, need)
      }
      // the core may have run before this app started (the small agent program is the core then): what it holds is
      // old, and was told while this app was not there (run.py tell_owner). Told again, every start of the app
      // would show the last fifty notifications once more
      if (told) {
        for (const event of got.events) {
          const said = exports.words(event)
          if (said) call(onEvent, { title: said.title, body: said.body, peer: event.peer })
        }
      }
      told = true
      after = got.last
    }
    if (!stopped) timer = setTimeout(round, key === null ? first : every)
  }

  timer = setTimeout(round, first)
  return {
    stop() {
      stopped = true
      clearTimeout(timer)
      if (asking) asking.destroy()
    },
  }
}
