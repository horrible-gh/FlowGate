import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

// Self-check runs use fresh trees. Install and verify in the same run.
const checks = {
  typecheck: ['run', 'typecheck:app'],
  tests: ['test', '--', 'tests/features/designer/inspector/testSpec', '--maxWorkers=1', '--minWorkers=1'],
  // F81-25: the scenario / report list the document window and the inspector windows share.
  list: ['test', '--', 'tests/features/documentWindow/testScenarioListHeader.0081.spec.ts', '--maxWorkers=1', '--minWorkers=1'],
}
const args = checks[process.argv[2]]
if (!args) {
  console.error('Usage: node scripts/verify-test-spec.mjs typecheck|tests|list')
  process.exit(2)
}
const cwd = fileURLToPath(new URL('..', import.meta.url))
const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm'
for (const command of [
  ['ci', '--include=dev', '--ignore-scripts', '--no-audit', '--no-fund'],
  args,
]) {
  console.log('Running npm ' + command.join(' '))
  const result = spawnSync(npm, command, { cwd, stdio: 'inherit' })
  if (result.error) console.error(result.error.message)
  if (result.status !== 0) process.exit(result.status ?? 1)
}
