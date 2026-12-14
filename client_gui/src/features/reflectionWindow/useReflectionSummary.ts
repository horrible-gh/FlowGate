// the card's Commit reflection summary for the documents tab's third line: read when the card is selected and again when
// the card's run moves (a commit is made while it runs, merges when it ends). No polling of its own; a failed read
// keeps the last summary and says so.
import { ref, watch, type Ref } from 'vue'
import { reflectionSummaryRead, type ReflectionSummary } from './reflectionApi'
import { reflectionErrorOf } from './reflectionWindows'
import type { ReflectionErrorKey } from './reflectionModel'

export interface ReflectionSummaryState {
  readonly summary: Readonly<Ref<ReflectionSummary | null>>
  readonly loading: Readonly<Ref<boolean>>
  readonly error: Readonly<Ref<ReflectionErrorKey | null>>
  reload(): void
}

/** `card` is the stored card (Flow + key) or null (a document Node, a card not saved yet); `moved` changes when its run moves. */
export function useReflectionSummary(card: () => { flowId: string; nodeKey: string } | null, moved: () => string): ReflectionSummaryState {
  const summary = ref<ReflectionSummary | null>(null)
  const loading = ref(false)
  const error = ref<ReflectionErrorKey | null>(null)
  let generation = 0

  function read(): void {
    const current = card()
    const mine = ++generation
    if (!current) {
      summary.value = null
      loading.value = false
      error.value = null
      return
    }
    loading.value = true
    reflectionSummaryRead(current.flowId, current.nodeKey).then(
      (value) => {
        if (mine !== generation) return
        summary.value = value
        error.value = null
        loading.value = false
      },
      (failure) => {
        if (mine !== generation) return
        error.value = reflectionErrorOf(failure)
        loading.value = false
      },
    )
  }

  // another card: the last card's numbers are not kept
  watch(() => { const current = card(); return current ? `${current.flowId}\n${current.nodeKey}` : '' }, () => { summary.value = null; error.value = null }, { flush: 'sync' })
  watch(() => `${card()?.flowId ?? ''}\n${card()?.nodeKey ?? ''}\n${moved()}`, read, { immediate: true })
  return { summary, loading, error, reload: read }
}
