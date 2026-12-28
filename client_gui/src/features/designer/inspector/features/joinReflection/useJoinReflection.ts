// Whether the join card's reflection line is shown: only a join the server keeps has a reflection.
import { computed, type Ref } from 'vue'
import { inspectorCardNodeKey, isJoinTarget, type InspectorTarget } from '../../inspectorTarget'

export function useJoinReflectionVisible(target: Readonly<Ref<InspectorTarget | null>>): Readonly<Ref<boolean>> {
  return computed(() => isJoinTarget(target.value) && inspectorCardNodeKey(target.value) !== null)
}
