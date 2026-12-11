import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { runBandTone, runBandView, type DesignerRunFacts } from '@/features/designer/top/designerTop'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'

const band = (facts: DesignerRunFacts) => runBandView(facts)!

const mountToolbar = (runBand: ReturnType<typeof runBandView>, extra: Record<string, unknown> = {}) =>
  mountApp(DesignerToolbar, {
    props: { runPhase: runBand?.phase ?? 'idle', density: 'normal', zoom: 100, runBand, ...extra },
  }).then(({ wrapper }) => wrapper)

describe('the run band tone', () => {
  it.each([
    [{ status: 'running', mode: 'full', runningExecutionCount: 1 }, 'info'],
    [{ status: 'running', mode: 'step', runningExecutionCount: 0 }, 'info'],
    [{ status: 'idle', idleReason: 'waiting_approval' }, 'warning'],
    [{ status: 'idle', idleReason: 'hold' }, 'warning'],
    [{ status: 'idle', idleReason: 'error' }, 'danger'],
    [{ status: 'idle', idleReason: 'blocked_rejected' }, 'danger'],
    [{ status: 'idle', idleReason: 'merge_conflict' }, 'danger'],
    [{ status: 'idle', idleReason: 'completed' }, 'success'],
    [{ status: 'idle', idleReason: 'step_done' }, 'neutral'],
    [{ status: 'idle', idleReason: 'something_new' }, 'neutral'],
    [{ status: 'paused', mode: 'full' }, 'warning'],
    [{ status: 'stopping' }, 'neutral'],
  ] as const)('gives runBandTone(%o) the tone %s', (facts, tone) => {
    expect(runBandTone(band(facts))).toBe(tone)
  })
})

describe('the toolbar run controls without a status area', () => {
  it.each([
    { status: 'idle', idleReason: 'completed' },
    { status: 'idle', idleReason: 'waiting_approval' },
    { status: 'idle', idleReason: 'error' },
    { status: 'idle', idleReason: 'blocked_rejected' },
    { status: 'idle', idleReason: 'merge_conflict' },
    { status: 'idle', idleReason: 'hold' },
    { status: 'idle', idleReason: 'step_done' },
    { status: 'running', mode: 'full', runningExecutionCount: 1, requestedExecutionCount: 1, executionLimit: 4, pendingPropagationCount: 2, pendingNodeKeys: ['gn_a'] },
    { status: 'paused' },
    { status: 'stopping' },
  ] as const)('removes the entire status area for %o while preserving run commands', async (facts) => {
    const w = await mountToolbar(runBandView(facts), { canValidate: true })
    expect(w.find('[data-test="designer-run-band"]').exists()).toBe(false)
    expect(w.find('.designer-run-band, .designer-run-dot, [role="status"]').exists()).toBe(false)
    expect(w.find('[data-test="designer-run-band-status"], [data-test="designer-run-band-detail"]').exists()).toBe(false)
    const commands = facts.status === 'running' ? ['run.pause', 'run.stop']
      : facts.status === 'paused' ? ['run.resume', 'run.stop']
      : facts.status === 'stopping' ? ['run.pause', 'run.stop'] : ['run.next', 'run.all']
    const buttons = w.findAll('[data-test="designer-tool-run"]')
    expect(buttons.map(button => button.attributes('data-command'))).toEqual(commands)
    expect(w.find('[data-command="run.validate"]').exists()).toBe(false)
    for (const button of buttons) await button.trigger('click')
    if (facts.status === 'stopping') {
      expect(buttons[0].attributes('disabled')).toBeDefined()
      expect(buttons[1].attributes('disabled')).toBeDefined()
      expect(buttons[1].text()).toContain('중지 중')
      expect(w.emitted('command')).toBeUndefined()
    } else {
      expect(w.emitted('command')).toEqual(commands.map((command) => [command]))
    }
  })

  it('shows the stop progress at once, retries only a failed request and restores execution after the server is idle', async () => {
    const targets = { project: true, group: true, flow: true }
    const w = await mountToolbar(runBandView({ status: 'running' }), { targets: { ...targets, runBusy: true, runStopping: true } })
    let button = w.get('[data-command="run.stop"]')
    expect(button.text()).toContain('중지 중')
    expect(button.attributes('disabled')).toBeDefined()
    await w.setProps({ runPhase: 'stopping', targets })
    button = w.get('[data-command="run.stop"]')
    expect(button.text()).toContain('중지 중')
    expect(button.attributes('disabled')).toBeDefined()
    expect(w.find('[data-command="run.all"]').exists()).toBe(false)
    const pause = w.get('[data-command="run.pause"]')
    expect(pause.attributes('disabled')).toBeDefined()
    await pause.trigger('click')
    expect(w.emitted('command')).toBeUndefined()
    await w.setProps({ targets: { ...targets, runStopRetry: true } })
    button = w.get('[data-command="run.stop"]')
    expect(button.text()).toContain('중지 재시도')
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    expect(w.emitted('command')).toEqual([['run.stop']])
    await w.setProps({ runPhase: 'idle', targets })
    expect(w.find('[data-command="run.stop"]').exists()).toBe(false)
    expect(w.find('[data-command="run.pause"]').exists()).toBe(false)
    expect(w.get('[data-command="run.all"]').attributes('disabled')).toBeUndefined()
  })

  it('has no status area without a run or a work target', async () => {
    expect((await mountToolbar(null)).find('[role="status"]').exists()).toBe(false)
    expect((await mountToolbar(runBandView({ status: 'idle', idleReason: 'error' }), { disabled: true })).find('[role="status"]').exists()).toBe(false)
  })
})
