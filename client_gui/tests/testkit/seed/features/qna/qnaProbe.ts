// The Q&A state of a document without any screen: a part that only calls the state and opens it, for the rules of sending.
import { defineComponent, type PropType, type ShallowUnwrapRef } from 'vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { useQna, type QnaState } from '@/features/qna/useQna'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const probe = defineComponent({
  props: { target: { type: Object as PropType<InspectorTarget>, required: true } },
  setup(props, { expose }) {
    expose(useQna(() => props.target))
    return () => null
  },
})

/** Mount the state on a target and wait until its reads are answered; `state` gives its members (values, not refs). */
export async function qnaProbeMount(target: InspectorTarget) {
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(probe, { props: { target } })
  frames.open()
  await settle(3)
  return { wrapper, frames, state: exposed<ShallowUnwrapRef<QnaState>>(wrapper) }
}
