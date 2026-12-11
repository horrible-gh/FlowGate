import { describe, expect, it } from 'vitest'
import InspectorOriginBadge from '@/features/designer/inspector/parts/InspectorOriginBadge.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('InspectorOriginBadge', () => {
  it('shows the default text and title of an origin, or the label and title the caller gives', async () => {
    const { wrapper: ai } = await mountApp(InspectorOriginBadge, { props: { origin: 'ai' } })
    expect(ai.text()).toBe('🤖 AI')
    expect(ai.get('[data-test="inspector-origin-badge"]').attributes('data-origin')).toBe('ai')
    expect(ai.get('[data-test="inspector-origin-badge"]').attributes('title')).toBe('AI 위임이 전개한 Node')
    const { wrapper: wp } = await mountApp(InspectorOriginBadge, { props: { origin: 'wp', label: '작성 사람', title: '사람 WP: 사람이 쓰고 사람이 전개' } })
    expect(wp.text()).toBe('작성 사람')
    expect(wp.get('[data-test="inspector-origin-badge"]').attributes('title')).toBe('사람 WP: 사람이 쓰고 사람이 전개')
  })
})
