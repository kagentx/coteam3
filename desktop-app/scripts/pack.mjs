// Make the Mac app out of this folder: out.noindex/Co Team 3-darwin-arm64/Co Team 3.app
//
//   node scripts/pack.mjs --unsigned     an app for this Mac only: sealed, but signed by nobody
//   node scripts/pack.mjs                signed with the Developer ID certificate that APPLE_SIGNING_IDENTITY names
//                                        (scripts/release.sh sets it)
//
// scripts/prepare.sh has to have run first: build/python and build/core go into the app as they are.
//
// Three steps, in this order, because each one changes what the next one seals:
//   1. package: Electron, the code of this folder as one archive (app.asar), the Python and the core beside it
//   2. switches (fuses): what Electron may never do in this app is switched off inside its program file
//   3. sign
// After step 1 nothing may change app.asar or Info.plist: the packager wrote down what the archive is, in
// Info.plist and inside Electron itself, and an app whose archive is another one does not start. A fix to the code
// means packaging again.
import fs from 'node:fs'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { packager } from '@electron/packager'
import { flipFuses, FuseVersion, FuseV1Options } from '@electron/fuses'
import * as osxSign from '@electron/osx-sign'

const HERE = path.resolve(import.meta.dirname, '..')
process.chdir(HERE)

const NAME = 'Co Team 3'
const VERSION = JSON.parse(fs.readFileSync('package.json', 'utf8')).version      // one place says it: package.json
const unsigned = process.argv.includes('--unsigned')
const identity = process.env.APPLE_SIGNING_IDENTITY || ''

const stop = (why) => { console.error('pack: ' + why); process.exit(1) }

for (const arg of process.argv.slice(2)) {
  if (arg !== '--unsigned') stop(`do not know '${arg}' (only --unsigned)`)
}
if (!unsigned && !identity) {
  stop('APPLE_SIGNING_IDENTITY is not set. Run scripts/release.sh, or pass --unsigned for an app that only this Mac opens.')
}
// What the app is made of. Each of these is somebody's work; without one of them the app would be built and not start.
for (const needed of ['src/main.js', 'src/preload.js', 'pages/failed.html', 'assets/tray.png', 'assets/icon.icns',
  'build/python/bin/python3', 'build/core/run.py']) {
  if (!fs.existsSync(needed)) stop(`${needed} is not there` + (needed.startsWith('build/') ? ' (run scripts/prepare.sh first)' : ''))
}

// 1. Package. The archive holds package.json, src/, pages/ and assets/tray.png, and nothing else of this folder.
// The Python and the core are not in the archive: both are handed to other programs, which cannot read inside one.
// Not signed here (no osxSign): the Python keeps the signature scripts/prepare.sh gave it.
const made = await packager({
  dir: '.',
  out: 'out.noindex',      // .noindex: Spotlight leaves such a folder alone, so the app in it is no second "Co Team 3" in the launcher
  overwrite: true,
  platform: 'darwin',
  arch: 'arm64',
  name: NAME,
  appBundleId: 'com.coteam3.app',
  appVersion: VERSION,
  buildVersion: VERSION,
  icon: 'assets/icon.icns',
  asar: true,
  prune: true,
  extraResource: ['build/python', 'build/core'],
  ignore: [/^\/(build|out|out\.noindex|scripts|test|node_modules|README\.md|package-lock\.json|\.npmrc|assets\/icon\.icns)($|\/)/],
})
if (made.length !== 1) stop('the packager made ' + made.length + ' apps, not one')
const app = path.resolve(made[0], NAME + '.app')
if (!fs.existsSync(app)) stop('the packager did not make ' + app)

// 2. The switches. All of them are named, with strictlyRequireAllFuses: a later Electron that has one more makes
// this fail instead of leaving the new one as it came.
await flipFuses(app, {
  version: FuseVersion.V1,
  strictlyRequireAllFuses: true,
  // The app cannot be run as a plain Node (ELECTRON_RUN_AS_NODE), told what to load (NODE_OPTIONS), or opened for
  // a debugger (--inspect): each would let another program run its own code as this app.
  [FuseV1Options.RunAsNode]: false,
  [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: false,
  [FuseV1Options.EnableNodeCliInspectArguments]: false,
  // It runs the archive and nothing else, and only the archive it was built with.
  [FuseV1Options.OnlyLoadAppFromAsar]: true,
  [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: true,
  // A page read from a file (the "did not start" page) gets no more rights than a page from the web.
  [FuseV1Options.GrantFileProtocolExtraPrivileges]: false,
  // The rest stay as Electron 45 ships them (read from its own program file with `electron-fuses read`).
  [FuseV1Options.EnableCookieEncryption]: false,
  [FuseV1Options.LoadBrowserProcessSpecificV8Snapshot]: false,
  [FuseV1Options.WasmTrapHandlers]: true,
})

// 3. Sign. Step 2 wrote into Electron's program file, so the signature it had is void: without this step the app
// does not start on a Mac with an Apple chip.
if (unsigned) {
  // Sealed, signed by nobody. Enough for this Mac; another Mac refuses it, notifications may not show, and
  // "open at login" may do nothing.
  execFileSync('codesign', ['--force', '--deep', '--sign', '-', app], { stdio: 'inherit' })
} else {
  const inside = (file) => file.slice(app.length)
  // @electron/osx-sign 2.x has `sign`, which returns a promise; 1.x called it `signAsync`.
  const sign = osxSign.signAsync ?? osxSign.sign
  await sign({
    app,
    identity,
    // The Python and the core are left alone: scripts/prepare.sh signed the Python's three program files with the
    // same certificate and no entitlements, and the rest of both folders is data that the app's seal covers.
    ignore: (file) => inside(file).startsWith('/Contents/Resources/python/') || inside(file).startsWith('/Contents/Resources/core/'),
    // The helper apps (window, graphics, plug-in) keep the entitlements the signing tool has for each of them.
    // Everything else gets the hardened runtime and this folder's entitlements, which allow one thing. Only
    // the helper apps themselves are meant: the Electron framework has a folder "Helpers" with two programs
    // of its own, which are not helper apps and get this folder's entitlements like the rest.
    optionsForFile: (file) => /^\/Contents\/Frameworks\/[^/]+ Helper( \([A-Za-z]+\))?\.app(\/|$)/.test(inside(file))
      ? {}
      : { hardenedRuntime: true, entitlements: path.join(HERE, 'scripts', 'entitlements.plist') },
  })
}
execFileSync('codesign', ['--verify', '--deep', '--strict', app], { stdio: 'inherit' })

console.log('pack: ' + path.relative(HERE, app) + (unsigned ? ' (signed by nobody)' : ' (signed: ' + identity + ')'))
