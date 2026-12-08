import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const assetsDirectory = new URL('../dist/assets/', import.meta.url)
const assetPaths = readdirSync(assetsDirectory, { withFileTypes: true })
  .filter((entry) => entry.isFile() && entry.name.endsWith('.js'))
  .map((entry) => join(assetsDirectory.pathname, entry.name))
const forbiddenTestMarkers = [
  'OPS_TEST_ONLY_CLUSTER_87934',
  'OPS_TEST_ONLY_EVENT_26531',
]
const bundledSource = assetPaths.map((path) => readFileSync(path, 'utf8')).join('\n')
const leakedMarker = forbiddenTestMarkers.find((marker) => bundledSource.includes(marker))

if (leakedMarker) {
  throw new Error(`Unit-test data leaked into the production bundle: ${leakedMarker}`)
}

console.log(`Checked ${assetPaths.length} production JavaScript asset(s); no unit-test markers found.`)
