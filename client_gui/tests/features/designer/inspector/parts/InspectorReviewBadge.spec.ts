import { describe, expect, it } from 'vitest'
import InspectorReviewBadge from '@/features/designer/inspector/parts/InspectorReviewBadge.vue'
import { mountApp } from '@testkit/mount/mountApp'

const mountBadge = async (props: Record<string, unknown>) => (await mountApp(InspectorReviewBadge, { props })).wrapper

describe('InspectorReviewBadge', () => {
  it.each([
    ['pass', 2, 0, 'AI 검수 2회 · 남은 지적 0'],
    ['warn', 1, null, 'AI 검수 1회 · 대응 필요'],
    ['run', 1, null, 'AI 검수 1회차 진행 중'],
    ['limit', 2, 1, '검수 횟수 소진 · 남은 지적 1'],
  ] as const)('%s state shows the shield count with the state color and the spelled-out title', async (state, count, remain, title) => {
    const w = await mountBadge({ count, state, remain })
    const badge = w.get('[data-test="inspector-review-badge"]')
    expect(badge.text()).toBe(`🛡 ${count}`)
    expect(badge.attributes('data-state')).toBe(state)
    expect(badge.attributes('title')).toBe(title)
  })

  it('emits click on a press and ignores a press while disabled', async () => {
    const w = await mountBadge({ count: 2, state: 'pass', remain: 0 })
    await w.get('button').trigger('click')
    expect(w.emitted('click')).toHaveLength(1)
    const off = await mountBadge({ count: 2, state: 'pass', remain: 0, disabled: true })
    await off.get('button').trigger('click')
    expect(off.emitted('click')).toBeUndefined()
  })
})
