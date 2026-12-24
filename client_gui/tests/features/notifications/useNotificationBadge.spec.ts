import { describe, expect, it } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import type { ExplorerProject } from '@/features/project/explorer/projectExplorerTree'
import { useNotificationBadge } from '@/features/notifications/useNotificationBadge'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('useNotificationBadge', () => {
  it('keeps a quiet bell until content changes and acknowledges changes while open', async () => {
    const clock = fakeClock()
    const project = { groups: [{ flows: [{ id: 'p.m.1' }] }] } as unknown as ExplorerProject
    const open = ref(false)
    let id = 1
    let flowTitle = 'First name'
    let failing = false
    const answer = (body: unknown) => () => (failing ? serverError() : apiFake.ok(body))
    apiFake.on('GET /api/v1/ai-invoke/active-all', answer({ runs: [], paused: [] }))
    apiFake.on('GET /api/v1/projects/:id/notifications', answer({ ai_invoke_runs: { items: [] } }))
    apiFake.on('GET /api/v1/q', () => (failing ? serverError() : apiFake.ok({ items: [{ doc_id: `p.m.${id}.0001-T`, seq: 1, title: 'Question', type_code: 'T', project_id: 'p', project_name: 'Alpha', flow_title: flowTitle }] })))
    const Harness = defineComponent({
      setup() {
        const badge = useNotificationBadge(() => 'p', () => project, () => open.value)
        return () => h('button', { class: { unseen: badge.value } })
      },
    })
    const { wrapper } = await mountApp(Harness)
    const poll = async () => {
      await clock.advance(5000)
      await settle()
    }

    await settle(2)
    expect(wrapper.classes()).not.toContain('unseen')
    await poll()
    expect(wrapper.classes()).not.toContain('unseen')
    flowTitle = 'Second name' // The same question in a renamed Flow is not news.
    await poll()
    expect(wrapper.classes()).not.toContain('unseen')
    id = 2 // The same count with a different question must still notify.
    await poll()
    expect(wrapper.classes()).toContain('unseen')
    await poll()
    expect(wrapper.classes()).toContain('unseen')
    open.value = true
    await settle()
    expect(wrapper.classes()).not.toContain('unseen')
    id = 3
    await poll()
    expect(wrapper.classes()).not.toContain('unseen')
    open.value = false
    await poll()
    expect(wrapper.classes()).not.toContain('unseen')
    failing = true
    await poll()
    expect(wrapper.classes()).not.toContain('unseen')
    failing = false
    await poll()
    expect(wrapper.classes()).not.toContain('unseen')
    id = 4
    await poll()
    expect(wrapper.classes()).toContain('unseen')
  })
})
