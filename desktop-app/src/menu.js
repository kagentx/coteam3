// The menu at the top of the screen: what every Mac app has, and nothing that reloads or inspects the page
// in the app other people get.
const { Menu } = require('electron')

exports.set = (packaged) => {
  const view = [{ role: 'togglefullscreen' }]
  if (!packaged) view.push({ role: 'reload' }, { role: 'toggleDevTools' }) // while developing only
  Menu.setApplicationMenu(
    Menu.buildFromTemplate([{ role: 'appMenu' }, { role: 'editMenu' }, { label: 'View', submenu: view }, { role: 'windowMenu' }]),
  )
}
