// The Flow's test cases and groups as its window reads and writes them. Writes run one after another; the list is read
// again after each, because a write may change a case's key.
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { flowTestCaseList, testScenarioErrorOf, type FlowTestCaseList } from '@/features/document'

export function useFlowTestCases(flowId: () => string, onRead: (list: FlowTestCaseList) => void) {
  const status = ref<'loading' | 'ready' | 'error'>('loading')
  const list = shallowRef<FlowTestCaseList>({ groups: [], cases: [] })
  /** The last write was refused: the server's code (empty when it gave none). */
  const refusal = ref<string | null>(null)
  let sequence = 0, alive = true
  let queue: Promise<unknown> = Promise.resolve()
  onBeforeUnmount(() => { alive = false })

  async function load(): Promise<void> {
    const mine = ++sequence
    try {
      const read = await flowTestCaseList(flowId())
      if (mine !== sequence || !alive) return
      list.value = read; status.value = 'ready'
      onRead(read)
    } catch { if (mine === sequence && alive) status.value = 'error' }
  }
  /** Runs one write when the earlier ones are done. `last`: the window closes after it, so only a refusal reads the list. */
  function write(call: () => Promise<unknown>, last = false): Promise<boolean> {
    const run = async () => {
      if (!alive) return false
      refusal.value = null
      try { await call() } catch (error) {
        refusal.value = testScenarioErrorOf(error).code ?? ''
        await load()
        return false
      }
      if (!last) await load()
      return true
    }
    const result = queue.then(run)
    queue = result
    return result
  }
  return { status, list, refusal, load, write }
}
