import { describe, expect, it } from 'vitest'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'
import { isMenuCommandEnabled } from '@/features/designer/top/designerTop'
import { mountApp } from '@testkit/mount/mountApp'

const buttons = async (props: Record<string, unknown>) => {
  const { wrapper } = await mountApp(DesignerToolbar, {
    props: { runMode: null, runPhase: 'idle', density: 'normal', zoom: 100, ...props },
  })
  const state = (command: string) => (wrapper.find(`[data-command="${command}"]`).element as HTMLButtonElement).disabled
  return { wrapper, state }
}

describe('undo and redo controls', () => {
  it('Undo / Redo follow canUndo / canRedo and emit the same commands as the menu', async () => {
    const { wrapper: w, state } = await buttons({ canUndo: true, canRedo: false })
    expect([state('edit.undo'), state('edit.redo')]).toEqual([false, true])
    await w.find('[data-command="edit.undo"]').trigger('click')
    await w.find('[data-command="edit.redo"]').trigger('click')       // disabled: no event
    expect(w.emitted('command')).toEqual([['edit.undo']])
    await w.setProps({ canUndo: false, canRedo: true })
    expect([state('edit.undo'), state('edit.redo')]).toEqual([true, false])
    await w.setProps({ disabled: true, canRedo: true })
    expect(state('edit.redo')).toBe(true)
  })

  it('without the flags both stay available as before; the Run menu rerun is a different command', async () => {
    const { state } = await buttons({})
    expect([state('edit.undo'), state('edit.redo')]).toEqual([false, false])
    const targets = { project: true, group: true, flow: true }
    expect(isMenuCommandEnabled('edit.undo', null, { ...targets, canUndo: false, canRedo: true })).toBe(false)
    expect(isMenuCommandEnabled('edit.redo', null, { ...targets, canUndo: false, canRedo: true })).toBe(true)
    expect(isMenuCommandEnabled('edit.redo', null, { ...targets, canRedo: false })).toBe(false)
    expect(isMenuCommandEnabled('edit.redo', null, { ...targets, flow: false, canRedo: true })).toBe(false)
    expect(isMenuCommandEnabled('run.rerun', 'idle', { ...targets, canRedo: false })).toBe(false)
    expect(isMenuCommandEnabled('run.rerun', 'running', targets)).toBe(false)
  })
})
