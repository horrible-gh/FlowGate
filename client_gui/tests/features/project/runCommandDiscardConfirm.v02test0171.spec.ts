// F171-3: the corrupt run command record's discard asks through ConfirmDialog (no window.confirm).
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, defineComponent, h, reactive, ref } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
vi.mock('@/features/ai', async () => {
  const { reactive } = await import('vue')
  return {
    createRunResultWatch: () => ({
      state: reactive({ result: null, resultOpen: false, detailOpen: false, seq: 0 }),
      pending: reactive({}),
      armCommand: () => {}, observe: () => {}, forget: () => {}, recheck: () => {}, show: () => {}, clear: () => {}, dispose: () => {},
    }),
  }
})
vi.mock('@/features/project', async () => {
  const { reactive } = await import('vue')
  const store = reactive({ designerSessionOwner: null, loadFlowCommandResult: () => new Promise(() => {}) })
  return { useProjectStore: () => store }
})
import { useRunResults } from '@/features/designer/shell/useRunResults'

const mounted: VueWrapper[] = []
afterEach(() => { mounted.splice(0).forEach(w => w.unmount()); vi.restoreAllMocks() })

function setup() {
  const discard = { f: vi.fn(async () => {}), g: vi.fn(async () => {}) }
  const recovery = (flowId: 'f' | 'g') => ({ key: 'corrupt', discardCorrupt: discard[flowId] as (() => Promise<void>) | null })
  const state = reactive({
    activeFlowId: 'f' as string | null,
    tabs: [{ flowId: 'f', projectId: 'p', name: 'F' }, { flowId: 'g', projectId: 'p', name: 'G' }],
    runs: { f: { commandRecovery: recovery('f') }, g: { commandRecovery: recovery('g') } } as Record<string, any>,
  })
  const center = { state, activeRun: computed(() => (state.activeFlowId ? state.runs[state.activeFlowId] : null)), runStatus: () => ({ run: null }) }
  let api!: ReturnType<typeof useRunResults>
  mounted.push(mount(defineComponent({
    setup() {
      api = useRunResults({ center: center as any, projectId: ref('p'), toasts: ref([]), tellRunWait: () => {} })
      return () => h('div')
    },
  })))
  const confirm = vi.spyOn(window, 'confirm')
  return { state, api, discard, confirm }
}

describe('corrupt run command discard confirm (F171-3)', () => {
  it('opens the dialog, and confirming discards once', () => {
    const { api, discard, confirm } = setup()
    api.discardCorruptRunCommand()
    expect(api.discardConfirmOpen.value).toBe(true)
    expect(discard.f).not.toHaveBeenCalled()
    api.confirmDiscardCorrupt()
    expect(discard.f).toHaveBeenCalledTimes(1)
    expect(api.discardConfirmOpen.value).toBe(false)
    expect(confirm).not.toHaveBeenCalled()
  })

  it('cancelling discards nothing', () => {
    const { api, discard } = setup()
    api.discardCorruptRunCommand()
    api.cancelDiscardCorrupt()
    expect(api.discardConfirmOpen.value).toBe(false)
    api.confirmDiscardCorrupt()
    expect(discard.f).not.toHaveBeenCalled()
  })

  it('a record gone while the dialog is open is not discarded', () => {
    const { api, state, discard } = setup()
    api.discardCorruptRunCommand()
    state.runs.f.commandRecovery = null
    api.confirmDiscardCorrupt()
    expect(discard.f).not.toHaveBeenCalled()
    expect(api.discardConfirmOpen.value).toBe(false)
  })

  it('discards the Flow it was asked on, not a tab made active meanwhile', () => {
    const { api, state, discard } = setup()
    api.discardCorruptRunCommand()
    state.activeFlowId = 'g'
    api.confirmDiscardCorrupt()
    expect(discard.f).toHaveBeenCalledTimes(1)
    expect(discard.g).not.toHaveBeenCalled()
  })

  it('does not open without a discardable record', () => {
    const { api, state } = setup()
    state.runs.f.commandRecovery.discardCorrupt = null
    api.discardCorruptRunCommand()
    expect(api.discardConfirmOpen.value).toBe(false)
  })
})
