import { describe, expect, it } from 'vitest'
import ReflectionLine from '@/features/designer/inspector/features/taskCard/ReflectionLine.vue'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { mountApp } from '@testkit/mount/mountApp'
import {
  REFLECTION_FLOW,
  reflectionServer,
  reflectionTarget,
} from '@testkit/seed/features/designer/inspector/features/taskCard/reflectionServer'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

async function openLine() {
  const clock = fakeClock()
  const frames = projectEventFrames()
  const server = reflectionServer()
  const { wrapper } = await mountApp(ReflectionLine, { props: { target: reflectionTarget(), editable: true } })
  await settle()
  frames.open()
  await settle()
  const openButton = () => wrapper.get('[data-test="inspector-reflection-open"]')
  return { clock, frames, server, openButton }
}

describe('ReflectionLine summary refresh', () => {
  it('reads the summary again when a document of the Flow is decided, with no run movement', async () => {
    const { clock, frames, server, openButton } = await openLine()
    expect(server.reads()).toHaveLength(1)
    expect(openButton().attributes('disabled')).toBeDefined()
    server.setCommits(1)
    frames.emit('doc_review_status_changed', { groupId: REFLECTION_FLOW, docId: 'doc_report' })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS - 1)
    await settle()
    expect(server.reads()).toHaveLength(1)
    await clock.advance(1)
    await settle()
    expect(server.reads()).toHaveLength(2)
    expect(openButton().attributes('disabled')).toBeUndefined()
  })

  it('reads again on the canvas event the server sends after the approval commit', async () => {
    const { clock, frames, server, openButton } = await openLine()
    expect(server.reads()).toHaveLength(1)
    expect(openButton().attributes('disabled')).toBeDefined()
    server.setCommits(1)
    frames.emit('graph_canvas_changed', { groupId: REFLECTION_FLOW, payload: { flow_id: REFLECTION_FLOW, reason: 'documents' } })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS - 1)
    await settle()
    expect(server.reads()).toHaveLength(1)
    await clock.advance(1)
    await settle()
    expect(server.reads()).toHaveLength(2)
    expect(openButton().attributes('disabled')).toBeUndefined()
  })

  it('ignores the events of another Flow', async () => {
    const { clock, frames, server, openButton } = await openLine()
    expect(openButton().attributes('disabled')).toBeDefined()
    frames.emit('doc_review_status_changed', { groupId: 'elsewhere', docId: 'doc_report' })
    frames.emit('graph_canvas_changed', { groupId: 'elsewhere', payload: { flow_id: 'elsewhere', reason: 'documents' } })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
    expect(server.reads()).toHaveLength(1)
  })
})
