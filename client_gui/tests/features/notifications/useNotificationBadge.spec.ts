import { describe, expect, it, onTestFinished } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { setCurrentUser } from '@/core/auth/currentUser'
import { useNotificationBadge } from '@/features/notifications/useNotificationBadge'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('useNotificationBadge', () => {
  it('keeps a quiet bell until content changes and acknowledges changes while open', async () => {
    const clock = fakeClock()
    eventSourceFake()
    const open = ref(false)
    let id = 1
    let flowTitle = 'First name'
    let failing = false
    const answer = (body: unknown) => () => (failing ? serverError() : apiFake.ok(body))
    apiFake.on('GET /api/v1/ai-invoke/active-all', answer({ runs: [], paused: [] }))
    apiFake.on('GET /api/v1/notifications', answer({ ai_invoke_runs: { items: [] } }))
    apiFake.on('GET /api/v1/q', () => (failing ? serverError() : apiFake.ok({ items: [{ doc_id: `p.m.${id}.0001-T`, seq: 1, title: 'Question', type_code: 'T', project_id: 'p', project_name: 'Alpha', flow_title: flowTitle }] })))
    const Harness = defineComponent({
      setup() {
        const badge = useNotificationBadge(() => 'p', () => open.value)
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

  it('keeps the mark over a project switch, hears only the open project and starts over for another person', async () => {
    const clock = fakeClock()
    const events = eventSourceFake()
    setCurrentUser({ username: 'first', email: null, isAdmin: false })
    onTestFinished(() => { setCurrentUser(null) })
    const projectId = ref<string | null>(null)
    let runs: unknown[] = []
    apiFake.on('GET /api/v1/ai-invoke/active-all', apiFake.ok({ runs: [], paused: [] }))
    apiFake.on('GET /api/v1/notifications', () => apiFake.ok({ ai_invoke_runs: { items: runs } }))
    apiFake.on('GET /api/v1/q', apiFake.ok({ items: [] }))
    const Harness = defineComponent({
      setup() {
        const badge = useNotificationBadge(() => projectId.value)
        return () => h('button', { class: { unseen: badge.value } })
      },
    })
    const { wrapper } = await mountApp(Harness)
    await settle(2)
    expect(events.connections).toHaveLength(0)
    runs = [{ run_id: 'done', project_id: 'q' }] // A run of a project that is not open.
    await clock.advance(5000)
    await settle()
    expect(wrapper.classes()).toContain('unseen')

    for (const id of ['p', 'q']) {
      projectId.value = id
      await settle(2)
      expect(wrapper.classes()).toContain('unseen')
    }
    expect(events.connections.map((connection) => connection.closed)).toEqual([true, false])

    setCurrentUser({ username: 'second', email: null, isAdmin: false })
    await settle(2)
    expect(wrapper.classes()).not.toContain('unseen')
    await clock.advance(5000)
    await settle()
    expect(wrapper.classes()).not.toContain('unseen')
  })
})
