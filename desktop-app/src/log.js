// One line into ~/Library/Logs/Co Team 3/shell.log (or the file COTEAM3_SHELL_LOG names).
// The file is what its owner sends when the app does not start, so writing it must never stop the app.
const fs = require('fs')
const path = require('path')

let made = null // the file whose folder is known to be there: it is not made again for every line

exports.log = (line) => {
  let file
  let text
  const put = (folder) => {
    if (folder) fs.mkdirSync(path.dirname(file), { recursive: true })
    fs.appendFileSync(file, text, { mode: 0o600 }) // a new file is for its owner only
    made = file
  }
  try {
    file = process.env.COTEAM3_SHELL_LOG || path.join(process.env.HOME || '', 'Library/Logs/Co Team 3/shell.log')
    // one thing that happened is one line: what came from outside (a name, an address) may not start another
    text = Math.floor(Date.now() / 1000) + ' ' + String(line).replace(/[\r\n]/g, ' ') + '\n'
    put(made !== file)
  } catch (_) {
    // the folder may have been taken away since: made again, and the line written once more
    made = null
    try {
      put(true)
    } catch (_) {
      // nowhere to say it
    }
  }
}
