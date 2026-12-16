import { relative, sep } from 'node:path'
import type { File, Reporter } from 'vitest'

const LIMIT_SECONDS = 20

const numberOr0 = (value: unknown): number => (typeof value === 'number' && Number.isFinite(value) ? value : 0)

// Preparation, collection, setup, the tests themselves and teardown all count toward the limit.
function fileSeconds(file: File): number {
  const loose = file as unknown as Record<string, unknown>
  const milliseconds = numberOr0(loose.prepareDuration) + numberOr0(loose.collectDuration)
    + numberOr0(loose.setupDuration) + numberOr0(file.result?.duration)
  return milliseconds / 1000
}

export default class FileTimeReporter implements Reporter {
  onFinished(files: File[] = []): void {
    const slow: string[] = []
    for (const file of files) {
      const path = relative(process.cwd(), file.filepath).split(sep).join('/')
      const seconds = fileSeconds(file)
      console.log(`FILE-TIME ${path} ${seconds.toFixed(2)}`)
      if (seconds > LIMIT_SECONDS) {
        slow.push(path)
        console.log(`OVER-LIMIT ${path}`)
      }
    }
    // vitest never stops a file midway, so the slow file is reported here and the run ends as failed.
    if (slow.length > 0) process.exitCode = 1
  }
}
