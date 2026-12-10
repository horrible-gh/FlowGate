import { describe, expect, it } from 'vitest'
import { refusal, runControl } from '@testkit/seed/features/designer/center/runControlFixture'

describe('pre-confirm adoption assessment', () => {
  it.each(['all', 'next'] as const)('refuses %s before confirmation or start', async (mode) => {
    const { ctl, trail, runs } = runControl({ check: async () => refusal() })
    expect(await ctl.run('f', mode)).toBe(false)
    expect(trail).not.toContain('prepare')
    expect(trail).not.toContain('start')
    expect(runs.f.error).toMatchObject({ kind: 'run', code: 'run_policy_undecided', status: 409, message: '', action: 'start', mode, stage: 'revision', outcome: 'rejected' })
    ctl.clear()
  })

  it('saves, assesses, confirms and then starts when allowed', async () => {
    const { ctl, trail } = runControl()
    expect(await ctl.run('f', 'all')).toBe(true)
    expect(trail.indexOf('save')).toBeLessThan(trail.indexOf('check'))
    expect(trail.indexOf('check')).toBeLessThan(trail.indexOf('prepare'))
    expect(trail.indexOf('prepare')).toBeLessThan(trail.indexOf('start'))
    ctl.clear()
  })

  it('retains the existing confirm/start flow when the assessment request fails', async () => {
    const { ctl, trail } = runControl({ check: async () => { throw new Error('offline') } })
    expect(await ctl.run('f', 'all')).toBe(true)
    expect(trail.filter((x) => x === 'prepare')).toHaveLength(1)
    expect(trail.filter((x) => x === 'start')).toHaveLength(1)
    ctl.clear()
  })

  it.each(['running', 'stopping', 'paused', null])('does not assess a %s run', async (status) => {
    const { ctl, trail } = runControl({ status })
    expect(await ctl.run('f', 'all')).toBe(status === null)
    expect(trail).not.toContain('check')
    expect(trail.filter((x) => x === 'prepare')).toHaveLength(status === null ? 1 : 0)
    ctl.clear()
  })

  it('assesses a confirmed latest candidate even when no draft will be confirmed', async () => {
    const { ctl, trail } = runControl({ status: 'idle', draft: false })
    expect(await ctl.run('f', 'next')).toBe(true)
    expect(trail.filter((x) => x === 'check')).toHaveLength(1)
    expect(trail).not.toContain('save')
    ctl.clear()
  })

  it('never assesses or confirms an unsaved candidate', async () => {
    const { ctl, trail } = runControl({ saved: false })
    expect(await ctl.run('f', 'all')).toBe(false)
    expect(trail).not.toContain('check')
    expect(trail).not.toContain('prepare')
    ctl.clear()
  })
})

describe('confirmed latest candidate', () => {
  it('refuses before start without creating or confirming a draft', async () => {
    const { ctl, trail } = runControl({ status: 'idle', draft: false, check: async () => refusal() })
    expect(await ctl.run('f', 'next')).toBe(false)
    expect(trail).not.toContain('prepare')
    expect(trail).not.toContain('save')
    expect(trail).not.toContain('start')
    ctl.clear()
  })
})
