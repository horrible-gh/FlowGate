import { describe, expect, it } from 'vitest'
import { cardCommandsPayload, toCardCommandRun, toCardCommands } from '@/features/document/api/cardCommands'

describe('card commands mapping', () => {
  it('maps the list and a run, and sends the list in the server names', () => {
    const data = toCardCommands({
      commands: [{ command: 'cp a b', cwd: '.', timeout_seconds: 60, on_failure: 'continue' }, { cwd: 'x' }],
      version: 2,
      editable: true,
      running: false,
      last_run: null,
    })
    expect(data).toEqual({ commands: [{ command: 'cp a b', cwd: '.', timeoutSeconds: 60, onFailure: 'continue' }], version: 2, editable: true, running: false, lastRun: null })
    expect(cardCommandsPayload(data.commands, 2)).toEqual({ commands: [{ command: 'cp a b', cwd: '.', timeout_seconds: 60, on_failure: 'continue' }], expected_version: 2 })
    expect(cardCommandsPayload([], null)).toEqual({ commands: [] })
    const mapped = toCardCommandRun({
      command_run_id: 'cmdrun_1',
      run_no: 2,
      status: 'failed',
      total: 2,
      succeeded: 0,
      stopped_at: 1,
      trigger: 'flow',
      results: [
        { index: 1, command: 'rsync', cwd: 'out', timeout_seconds: 60, on_failure: 'continue', status: 'failed', exit_code: 255, duration_ms: 10000, output_tail: 'ssh: timed out', output_truncated: true },
        { index: 2, command: 'cp', status: 'skipped' },
      ],
    })
    expect(mapped).toMatchObject({ runNo: 2, stoppedAt: 1, trigger: 'flow' })
    expect(mapped!.results.map((result) => [result.status, result.exitCode, result.outputTail])).toEqual([['failed', 255, 'ssh: timed out'], ['skipped', null, '']])
    expect(mapped!.results.map((result) => [result.cwd, result.timeoutSeconds, result.onFailure, result.outputTruncated])).toEqual([['out', 60, 'continue', true], ['.', null, 'stop', false]])
    expect(toCardCommandRun({})).toBeNull()
  })
})
