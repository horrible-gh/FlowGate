import { describe, expect, it } from 'vitest'
import type { WorktreeStatus } from '@/features/git/types'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { GROUP as G, PROJECT as P, mountPanel as mountGitPanel, text } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake } from '@testkit/seed/features/git/gitSourceFake'
import { worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { countWorktree } from '@testkit/seed/features/git/worktreePanelScreen'
import { apiFake } from '@testkit/network/apiFake'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The worktree area reads again when an AI run of the shown Flow ends. A card worker or chat run changes working
// files with no Git action of the panel. Frames of another Flow are ignored, a burst is one read, a reconnect reads
// again, and a Flow switch drops both a pending signal and a late answer of the old Flow.
const FLOW_B = { groupId: 'p.m.0002', name: '다른 Flow' }

const files = (n: number) => Array.from({ length: n }, (_, i) => worktreeFile(`src/f${i}.ts`))
const changed = () => text('git-worktree-summary-changed')

async function mountPanel(initial: WorktreeStatus) {
  // The run-current read of the Flow is answered by the network fake; no run is running.
  apiFake.on('GET /api/v1/flows/:id/runs/current', apiFake.ok({ run: null }))
  const clock = fakeClock()
  const stream = projectEventFrames(eventSourceFake())
  const wt = createWorktreeSourceFake({ status: initial })
  const fake = createGitSourceFake({}, { worktree: wt.source })
  const w = await mountGitPanel(fake)
  stream.open()
  await settle()
  return { wt, fake, w, stream, clock }
}

// Past the coalesce window, then let the reads answer.
async function passCoalesceWindow(clock: ReturnType<typeof fakeClock>) {
  await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
  await settle()
}

describe('worktree area follows AI runs of its Flow', () => {
  it('ai_invoke_finished of the shown Flow reads E1 again: the count goes from 0 to the files the run left', async () => {
    const { wt, stream, clock } = await mountPanel(worktreeStatus({ files: [] }))
    expect(changed()).toBe('0')
    const before = countWorktree(wt, 'loadStatus')
    // The run changed 16 files and committed nothing.
    wt.db.status = worktreeStatus({ files: files(16), worktreeToken: 'wt-2' })
    stream.emit('ai_invoke_finished', { project: P, groupId: G, docId: `${G}.0002-CH` })
    await passCoalesceWindow(clock)
    expect(countWorktree(wt, 'loadStatus')).toBe(before + 1)
    expect(wt.calls.filter((c) => c.method === 'loadStatus').at(-1)?.args[0]).toBe(G)
    expect(changed()).toBe('16')
  })

  it('chat_run_changes of the shown Flow reads again as well', async () => {
    const { wt, stream, clock } = await mountPanel(worktreeStatus({ files: [] }))
    wt.db.status = worktreeStatus({ files: files(3), worktreeToken: 'wt-2' })
    stream.emit('chat_run_changes', { project: P, groupId: G, payload: { group_id: G, files_changed: 3 } })
    await passCoalesceWindow(clock)
    expect(changed()).toBe('3')
  })

  it('a frame of another Flow, or one with no group, reads nothing', async () => {
    const { wt, stream, clock } = await mountPanel(worktreeStatus({ files: [] }))
    const before = countWorktree(wt, 'loadStatus')
    wt.db.status = worktreeStatus({ files: files(2), worktreeToken: 'wt-2' })
    stream.emit('ai_invoke_finished', { project: P, groupId: FLOW_B.groupId })
    stream.emit('chat_run_changes', { project: P, groupId: null })
    await passCoalesceWindow(clock)
    expect(countWorktree(wt, 'loadStatus')).toBe(before)
    expect(changed()).toBe('0')
  })

  it('a burst of run-end events is one read (E1 / E8 / E10 once each)', async () => {
    const { wt, stream, clock } = await mountPanel(worktreeStatus({ files: [] }))
    const e1 = countWorktree(wt, 'loadStatus')
    const e8 = countWorktree(wt, 'loadManualMerge')
    const e10 = countWorktree(wt, 'loadMergeResults')
    stream.emit('ai_invoke_finished', { project: P, groupId: G })
    stream.emit('chat_run_changes', { project: P, groupId: G })
    stream.emit('ai_invoke_finished', { project: P, groupId: G })
    await passCoalesceWindow(clock)
    expect(countWorktree(wt, 'loadStatus')).toBe(e1 + 1)
    expect(countWorktree(wt, 'loadManualMerge')).toBe(e8 + 1)
    expect(countWorktree(wt, 'loadMergeResults')).toBe(e10 + 1)
  })

  it('a reconnect of the event stream, where events may be missing, reads again', async () => {
    const { wt, stream, clock } = await mountPanel(worktreeStatus({ files: [] }))
    wt.db.status = worktreeStatus({ files: files(4), worktreeToken: 'wt-2' })
    stream.reconnect()
    await passCoalesceWindow(clock)
    expect(changed()).toBe('4')
  })

  it('reads while the tab is hidden too, so the count badge stays right', async () => {
    const { wt, w, stream, clock } = await mountPanel(worktreeStatus({ files: [] }))
    await w.setProps({ active: false })
    await settle()
    const before = countWorktree(wt, 'loadStatus')
    stream.emit('ai_invoke_finished', { project: P, groupId: G })
    await passCoalesceWindow(clock)
    expect(countWorktree(wt, 'loadStatus')).toBe(before + 1)
  })

  it('a Flow switch drops a late answer of the old Flow, and old-Flow frames no longer count', async () => {
    const { wt, w, stream, clock } = await mountPanel(worktreeStatus({ files: files(1) }))
    const late = deferred<WorktreeStatus>()
    wt.once('loadStatus', () => late.promise)
    stream.emit('ai_invoke_finished', { project: P, groupId: G })
    await passCoalesceWindow(clock)
    expect(wt.calls.filter((c) => c.method === 'loadStatus').at(-1)?.args[0]).toBe(G)
    await w.setProps({ flow: FLOW_B })
    await settle()
    expect(wt.calls.filter((c) => c.method === 'loadStatus').at(-1)?.args[0]).toBe(FLOW_B.groupId)
    expect(changed()).toBe('1')
    late.resolve(worktreeStatus({ files: files(9), worktreeToken: 'wt-old' }))
    await settle()
    expect(changed()).toBe('1')
    const before = countWorktree(wt, 'loadStatus')
    stream.emit('ai_invoke_finished', { project: P, groupId: G })
    await passCoalesceWindow(clock)
    expect(countWorktree(wt, 'loadStatus')).toBe(before)
  })

  it('a Flow switch inside the coalesce window drops the pending signal of the old Flow', async () => {
    const { wt, w, stream, clock } = await mountPanel(worktreeStatus({ files: files(1) }))
    stream.emit('ai_invoke_finished', { project: P, groupId: G })
    await w.setProps({ flow: FLOW_B })
    await settle()
    const before = countWorktree(wt, 'loadStatus')
    await passCoalesceWindow(clock)
    expect(countWorktree(wt, 'loadStatus')).toBe(before)
  })
})
