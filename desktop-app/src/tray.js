// The icon in the menu bar: it stays when the window is closed, shows beside itself how many answers wait
// for their owner, and has the small menu with "open at login" and "quit".
const fs = require('fs')
const { app, Menu, Tray, nativeImage } = require('electron')
const { t } = require('./words')

const NAME = 'Co Team 3'

let tray = null
let menu = null // made when the words change (words.js): the check mark is said again from what macOS says
let make = null // makes the menu in the language of now
let need = 0

exports.create = ({ icon, onOpen, onQuick, onQuit, packaged, log }) => {
  if (tray) return
  // black and see-through, 44x44 for a 22-point icon: macOS tints it for a light or a dark menu bar
  const image = nativeImage.createFromBuffer(fs.readFileSync(icon), { scaleFactor: 2 })
  image.setTemplateImage(true)

  // Does macOS open the app at login now. Only the built app can be opened at login.
  const status = () => {
    try {
      return String(app.getLoginItemSettings().status)
    } catch (err) {
      return 'unknown (' + err.message + ')'
    }
  }

  // The check mark was clicked: Electron has flipped it already, so it says what its owner wants.
  const atLogin = (item) => {
    const want = item.checked
    if (!packaged) {
      item.checked = false
      log('open at login: false (could not be set)')
      return
    }
    try {
      app.setLoginItemSettings({ openAtLogin: want })
    } catch (_) {
      // what macOS says below is what counts
    }
    const now = status()
    const state = now === 'enabled'
    item.checked = state // the mark shows what is, not what was asked for
    if (state === want) {
      log('open at login: ' + state + ' (set)')
    } else {
      log('open at login: ' + state + ' (could not be set)')
      log('open at login status: ' + now)
    }
  }

  make = () =>
    Menu.buildFromTemplate([
      { label: t('打开 Co Team 3'), click: () => onOpen() },
      { label: t('快捷提问'), click: () => onQuick() },
      { label: t('登录这台 Mac 时自动打开'), type: 'checkbox', checked: packaged ? status() === 'enabled' : false, click: (item) => atLogin(item) },
      { label: t('退出'), click: () => onQuit() },
    ])
  menu = make()

  tray = new Tray(image)
  tray.setToolTip(NAME)
  // The menu is not handed to the icon: then a plain click would open it too. A click brings the window,
  // the other button brings the menu.
  tray.on('click', () => onOpen())
  tray.on('right-click', () => tray.popUpContextMenu(menu))
}

// How many answers wait for their owner: the number beside the icon, and said in full when pointed at.
exports.setNeed = (n) => {
  need = n
  if (!tray || tray.isDestroyed()) return
  tray.setTitle(n > 0 ? String(n) : '')
  tray.setToolTip(n > 0 ? t('{name}：{n} 条回答等你确认', { name: NAME, n }) : NAME)
}

// Its owner chose another language: the menu and what is said when the icon is pointed at, in that one.
exports.relabel = () => {
  if (!tray || tray.isDestroyed() || !make) return
  menu = make()
  exports.setNeed(need)
}
