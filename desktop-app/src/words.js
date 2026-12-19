// The words of the app's own parts (the menu bar's menu, notifications, the quick question window's title), in the
// language its owner reads the app in. The core says which (/api/badge: lang): the
// one chosen on the account, else the one of the window. Until it has said, the Mac's own first language.
// As in the core (coteam3/lang.py), each is written in Chinese where it is used, and that is its key here.
const EN = {
  '同事': 'A teammate',
  '{who} 问了你一个问题': '{who} asked you a question',
  '草稿已写好，有 {n} 处拿不准，等你确认': 'The draft is ready, with {n} things it is not sure about. It waits for you to confirm',
  '草稿已写好，等你确认': 'The draft is ready and waits for you to confirm',
  '这次没有写出草稿，要你自己回答': 'No draft this time: answer it yourself',
  '{who} 没有回答你的问题': "{who} didn't answer your question",
  '打开看看原因': 'Open it to see why',
  '{who} 想和你当面聊': '{who} would like to talk in person',
  '你问的问题改成当面聊': 'Your question will be talked over in person',
  '{who} 的 Agent 回答了你': "{who}'s agent answered you",
  '本人没看过，打开看看回答': "{who} hasn't seen it. Open it to read the answer",
  '{who} 回答了你': '{who} answered you',
  '打开看看回答': 'Open it to read the answer',
  '已自动回答 {who}': 'Answered {who} automatically',
  '没有经过你确认。打开可以查看或重新回答': 'You did not confirm it. Open it to read it or answer again',
  '通知能弹出来了。之后同事问你问题、草稿写好时，会这样提醒你。': 'Notifications work. From now on you will be told like this when a teammate asks you something and when a draft is ready.',
  '打开 Co Team 3': 'Open Co Team 3',
  '快捷提问': 'Quick question',
  '登录这台 Mac 时自动打开': 'Open when you log in to this Mac',
  '退出': 'Quit',
  '{name}：{n} 条回答等你确认': '{name}: {n} answers wait for you to confirm',
}
const TABLES = { en: EN }

let now = 'zh'

// What macOS or the core calls a language ('zh-Hans-CN', 'en-US', 'en') -> 'zh' or 'en'.
exports.of = (code) => (/^zh/i.test(String(code || '')) ? 'zh' : 'en')
exports.set = (code) => {
  const was = now
  now = code === 'zh' || code === 'en' ? code : now
  return now !== was
}
exports.now = () => now

exports.t = (text, fill) => {
  const table = TABLES[now]
  const said = (table && table[text]) || text
  return fill ? said.replace(/\{(\w+)\}/g, (m, k) => (k in fill ? String(fill[k]) : m)) : said
}
