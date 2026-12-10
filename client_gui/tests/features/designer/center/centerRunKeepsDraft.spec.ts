import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { refusal, runSource } from '@testkit/seed/features/designer/center/runControlFixture'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const sessions: DesignerCenterSession[] = []

beforeEach(() => {
  fakeClock() // no save timer fires on its own: the tests release saves and reads themselves
})
afterEach(() => {
  sessions.splice(0).forEach((center) => center.dispose())
})

describe('Center draft preservation', () => {
  it.each(['all', 'next'] as const)('keeps cards, edges, editing and saved draft after refused %s and re-entry', async (mode) => {
    const trail: string[] = []
    const source = runSource(trail, { check: async () => refusal() })
    const center = createDesignerCenterSession({ source })
    sessions.push(center)
    center.setProject('p')
    center.openFlow({ projectId: 'p', flowId: 'f', flowName: 'Isolated' })
    await settle(2)
    expect(await center.runFlow('f', mode)).toBe(false)
    await settle(2)
    expect(trail).not.toContain('confirm')
    expect(trail).not.toContain('start')
    expect(center.state.runs.f.error?.code).toBe('run_policy_undecided')
    const assertGraph = () => {
      const load = center.state.graphs.f
      expect(load.status).toBe('ready')
      if (load.status !== 'ready') throw new Error('not ready')
      expect(load.graph.nodes.map((n) => n.id)).toEqual(['root', 'new-card'])
      expect(load.graph.edges.map((e) => e.id)).toEqual(['edge'])
      expect(load.graph.draft?.editable).toBe(true)
      expect(center.activeRunMarks.value.lock).toBeNull()
    }
    assertGraph()
    expect(await center.runFlow('f', mode)).toBe(false)
    await settle(2)
    assertGraph()
    center.closeFlow('f')
    center.openFlow({ projectId: 'p', flowId: 'f', flowName: 'Isolated' })
    await settle(2)
    assertGraph()
    expect(trail).not.toContain('confirm')
    expect(trail).not.toContain('start')
  })

  it('waits for a pending draft save before checking the server candidate', async () => {
    const trail: string[] = []
    let finish!: () => void
    const source = runSource(trail, {
      check: async () => refusal(),
      saveDraft: (version) => new Promise((resolve) => { finish = () => resolve({ version: version + 1, keyMap: {} }) }),
    })
    const center = createDesignerCenterSession({ source, draftSaveDelayMs: 10000 })
    sessions.push(center)
    center.setProject('p')
    center.openFlow({ projectId: 'p', flowId: 'f', flowName: 'Isolated' })
    await settle(2)
    expect(center.removeEdge('f', 'edge')).toBe(true)
    const command = center.runFlow('f', 'all')
    await settle(2)
    expect(trail.filter((x) => x === 'saveDraft')).toHaveLength(1)
    expect(trail).not.toContain('check')
    finish()
    expect(await command).toBe(false)
    expect(trail.filter((x) => x === 'check')).toHaveLength(1)
    expect(trail).not.toContain('confirm')
  })
})
