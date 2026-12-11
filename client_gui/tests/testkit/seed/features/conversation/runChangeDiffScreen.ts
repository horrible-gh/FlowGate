import RunChangeDiff from '@/features/conversation/RunChangeDiff.vue'
import type { RunFileDiff } from '@/features/conversation/types'
import { mountApp } from '@testkit/mount/mountApp'
import { readyDiff } from '@testkit/seed/features/conversation/runChangeData'

export async function renderRunChangeDiff(diff: RunFileDiff) {
  const { wrapper } = await mountApp(RunChangeDiff, { props: { fileDiff: readyDiff(diff) } })
  return wrapper
}
