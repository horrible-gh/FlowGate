// The Inspector frame mounted as the Designer mounts it: app texts, a store, quiet reads and the project event stream faked.
import type { VueWrapper } from '@vue/test-utils'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export interface MountedFrame {
  wrapper: VueWrapper
  /** The server side of the project event stream (already open). */
  frames: ProjectEventFrames
}

/** Mount the frame on a selection; `props` adds frame props such as `registry` or `unselected`. */
export async function mountFrame(selection: FlowGraphSelection | null, props: Record<string, unknown> = {}): Promise<MountedFrame> {
  answerReadsNotFound()
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection, ...props } })
  frames.open()
  await settle()
  return { wrapper, frames }
}
