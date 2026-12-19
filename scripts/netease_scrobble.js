'use strict'

// Keep platform-specific desktop log construction out of the Python process.
// The dependency is pinned in package.json and this wrapper communicates only
// through stdin/stdout so MUSIC_U never appears in a process command line.

const fs = require('fs')
const path = require('path')

async function main() {
  const chunks = []
  for await (const chunk of process.stdin) chunks.push(chunk)
  const query = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  const modulePath = path.join(
    __dirname,
    '..',
    'node_modules',
    '@neteasecloudmusicapienhanced',
    'api',
    'module',
    'scrobble_v1.js',
  )
  if (!fs.existsSync(modulePath)) {
    throw new Error('缺少网易云桌面日志依赖，请在机器人目录执行 npm install')
  }
  const scrobble = require(modulePath)
  const response = await scrobble(query, null)
  process.stdout.write(JSON.stringify(response.body || response))
}

main().catch((error) => {
  process.stderr.write(String(error && error.stack ? error.stack : error))
  process.exitCode = 1
})
