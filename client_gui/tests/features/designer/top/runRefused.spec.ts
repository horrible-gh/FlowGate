// A refused project.run turns the Toolbar's run buttons and the Run menu's run commands off, with the server's reason as
// the tooltip. A running run keeps its stop button; edit and file commands are not touched.
import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'
import { ALL_MENU_TARGETS, isMenuCommandEnabled } from '@/features/designer/top/designerTop'

const toolbar = (props: Record<string, unknown>) => mountApp(DesignerToolbar, {
  props: { density: 'normal', zoom: 100, targets: ALL_MENU_TARGETS, runPhase: 'idle', ...props },
}).then((mounted) => mounted.wrapper)
const runButtons = (w: Awaited<ReturnType<typeof toolbar>>) => w.findAll('[data-test="designer-tool-run"]')

describe('the Toolbar run buttons follow a refused project.run', () => {
  it('allowed (or not answered yet): both run buttons are on, no tooltip', async () => {
    const w = await toolbar({})
    expect(runButtons(w).map((b) => b.attributes('disabled'))).toEqual([undefined, undefined])
    expect(runButtons(w).map((b) => b.attributes('title'))).toEqual([undefined, undefined])
  })

  it('refused: both are off and the tooltip is the server\'s reason sentence', async () => {
    const w = await toolbar({ runRefused: true, runRefusedReason: '이 프로젝트에서 보기 전용 역할이라 할 수 없습니다(개발자 이상 필요).' })
    expect(runButtons(w).map((b) => b.attributes('disabled') !== undefined)).toEqual([true, true])
    expect(runButtons(w).map((b) => b.attributes('title'))).toEqual([expect.stringContaining('개발자 이상 필요'), expect.stringContaining('개발자 이상 필요')])
  })

  it('a running run keeps its ■ Stop button on even when project.run is refused (pause is off)', async () => {
    const w = await toolbar({ runPhase: 'running', runRefused: true, runRefusedReason: 'x' })
    const stop = runButtons(w).find((b) => b.attributes('data-command') === 'run.stop')
    expect(stop).toBeTruthy()
    expect(stop!.attributes('disabled')).toBeUndefined()
    expect(stop!.attributes('title')).toBeUndefined()
    const pause = runButtons(w).find((b) => b.attributes('data-command') === 'run.pause')
    expect(pause!.attributes('disabled')).toBeDefined()
  })

  it('Click on a refused run button emits nothing', async () => {
    const w = await toolbar({ runRefused: true, runRefusedReason: 'x' })
    await runButtons(w)[0]!.trigger('click')
    expect(w.emitted('command')).toBeUndefined()
  })
})

describe('the Run menu follows the same refusal (isMenuCommandEnabled)', () => {
  const refused = { ...ALL_MENU_TARGETS, runRefused: true }
  it('every run command but Stop is off for a refused person; edit / file commands are not touched', () => {
    for (const cmd of ['run.next', 'run.all', 'run.pause', 'run.resume'] as const) {
      expect(isMenuCommandEnabled(cmd, 'idle', ALL_MENU_TARGETS) || isMenuCommandEnabled(cmd, 'running', ALL_MENU_TARGETS) || isMenuCommandEnabled(cmd, 'paused', ALL_MENU_TARGETS)).toBe(true)
      for (const phase of ['idle', 'running', 'paused'] as const) expect(isMenuCommandEnabled(cmd, phase, refused)).toBe(false)
    }
    expect(isMenuCommandEnabled('run.stop', 'running', refused)).toBe(true)
    expect(isMenuCommandEnabled('edit.select-all', 'idle', refused)).toBe(true)
  })
})
