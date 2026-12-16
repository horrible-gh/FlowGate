import { describe, expect, it, vi } from 'vitest'
import { computed, defineComponent, h, reactive, ref } from 'vue'
import { mountApp } from '@testkit/mount/mountApp'
import { useRunResults } from '@/features/designer/shell/useRunResults'

// The discard of a corrupt run command record asks first, and only the confirmed request discards it.

async function setup() {
  const discard = { f: vi.fn(async () => {}), g: vi.fn(async () => {}) }
  const recovery = (flowId: 'f' | 'g') => ({ key: 'corrupt', discardCorrupt: discard[flowId] as (() => Promise<void>) | null })
  const state = reactive({
    activeFlowId: 'f' as string | null,
    tabs: [{ flowId: 'f', projectId: 'p', name: 'F' }, { flowId: 'g', projectId: 'p', name: 'G' }],
    runs: { f: { commandRecovery: recovery('f') }, g: { commandRecovery: recovery('g') } } as Record<string, any>,
  })
  const center = { state, activeRun: computed(() => (state.activeFlowId ? state.runs[state.activeFlowId] : null)), runStatus: () => ({ run: null }) }
  let api!: ReturnType<typeof useRunResults>
  await mountApp(defineComponent({
    setup() {
      api = useRunResults({ center: center as any, projectId: ref('p'), toasts: ref([]), tellRunWait: () => {} })
      return () => h('div')
    },
  }))
  return { state, api, discard }
}

describe('corrupt run command discard confirm', () => {
  it('opens the dialog, and confirming discards once', async () => {
    const { api, discard } = await setup()
    api.discardCorruptRunCommand()
    expect(api.discardConfirmOpen.value).toBe(true)
    expect(discard.f).not.toHaveBeenCalled()
    api.confirmDiscardCorrupt()
    expect(discard.f).toHaveBeenCalledTimes(1)
    expect(api.discardConfirmOpen.value).toBe(false)
  })

  it('cancelling discards nothing', async () => {
    const { api, discard } = await setup()
    api.discardCorruptRunCommand()
    api.cancelDiscardCorrupt()
    expect(api.discardConfirmOpen.value).toBe(false)
    api.confirmDiscardCorrupt()
    expect(discard.f).not.toHaveBeenCalled()
  })

  it('a record gone while the dialog is open is not discarded', async () => {
    const { api, state, discard } = await setup()
    api.discardCorruptRunCommand()
    state.runs.f.commandRecovery = null
    api.confirmDiscardCorrupt()
    expect(discard.f).not.toHaveBeenCalled()
    expect(api.discardConfirmOpen.value).toBe(false)
  })

  it('discards the Flow it was asked on, not a tab made active meanwhile', async () => {
    const { api, state, discard } = await setup()
    api.discardCorruptRunCommand()
    state.activeFlowId = 'g'
    api.confirmDiscardCorrupt()
    expect(discard.f).toHaveBeenCalledTimes(1)
    expect(discard.g).not.toHaveBeenCalled()
  })

  it('does not open without a discardable record', async () => {
    const { api, state } = await setup()
    state.runs.f.commandRecovery.discardCorrupt = null
    api.discardCorruptRunCommand()
    expect(api.discardConfirmOpen.value).toBe(false)
  })
})
