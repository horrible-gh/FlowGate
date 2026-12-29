import { ref } from 'vue'
import { openFlowInDesigner, type FlowOpenRequest } from '@/core/overlay/flowOpenPort'
import { readFlowArchive } from './flowArchiveApi'
import { FlowGraphApiError } from './flowGraphApi'

export type FlowOpenFailure = 'deleted' | 'forbidden' | 'other'

/** Why the Flow cannot be opened by this person, or null when it can. */
async function refusalOf(flowId: string): Promise<FlowOpenFailure | null> {
  try {
    await readFlowArchive(flowId, { ownRefusal: true })
    return null
  } catch (error) {
    if (!(error instanceof FlowGraphApiError)) return 'other'
    // The common permission check answers 403 without an error code, so the status decides.
    if (error.status === 403) return 'forbidden'
    return error.code === 'flow_not_found' ? 'deleted' : 'other'
  }
}

/** One [Open Flow] button: asks the server whether the Flow can be opened, then opens it in the Designer. */
export function useFlowOpen() {
  const opening = ref(false)
  const failure = ref<FlowOpenFailure | null>(null)

  /** Whether the Flow was opened; a press while one is under way does nothing. */
  async function open(request: FlowOpenRequest): Promise<boolean> {
    if (opening.value) return false
    opening.value = true
    failure.value = null
    try {
      failure.value = await refusalOf(request.flowId)
      return failure.value === null && await openFlowInDesigner(request)
    } finally {
      opening.value = false
    }
  }

  return { opening, failure, open }
}
