import { describe, expect, it } from 'vitest'
import EmptyState from '@/components/ui/EmptyState.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('EmptyState', () => {
  it('renders the caller-supplied title', async () => {
    const { wrapper } = await mountApp(EmptyState, { props: { title: 'No items yet' } })
    expect(wrapper.find('.ui-empty-state-title').text()).toBe('No items yet')
  })

  it('renders an optional description', async () => {
    const { wrapper } = await mountApp(EmptyState, {
      props: { title: 'No items yet', description: 'Create one to get started.' },
    })
    expect(wrapper.find('.ui-empty-state-description').text()).toBe('Create one to get started.')
  })

  it('omits the description paragraph when none is given', async () => {
    const { wrapper } = await mountApp(EmptyState, { props: { title: 'No items yet' } })
    expect(wrapper.find('.ui-empty-state-title').text()).toBe('No items yet')
    expect(wrapper.find('.ui-empty-state-description').exists()).toBe(false)
  })

  it('renders optional icon and action slots', async () => {
    const { wrapper } = await mountApp(EmptyState, {
      props: { title: 'No items yet' },
      slots: { icon: '<svg data-testid="icon" />', action: '<button class="create-btn">Create</button>' },
    })
    expect(wrapper.find('[data-testid="icon"]').exists()).toBe(true)
    expect(wrapper.find('.create-btn').exists()).toBe(true)
  })

  it('applies compact density', async () => {
    const { wrapper } = await mountApp(EmptyState, { props: { title: 'No items yet', compact: true } })
    expect(wrapper.classes()).toContain('ui-empty-state--compact')
  })

  it('has no domain-specific default of its own, only ever echoing caller props', async () => {
    const { wrapper } = await mountApp(EmptyState, { props: { title: '프로젝트가 없습니다' } })
    expect(wrapper.props()).toEqual({ title: '프로젝트가 없습니다', description: undefined, compact: false })
  })
})
