import { describe, expect, it } from 'vitest'
import ExplorerModeTabs from '@/features/designer/shell/ExplorerModeTabs.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('left Dock header', () => {
  it('shows a Project title and a collapse button with no tabs, and dims the row while there is no work target', async () => {
    const { wrapper } = await mountApp(ExplorerModeTabs)

    // The title is plain text: nothing in the header can be chosen.
    expect(wrapper.get('[data-test="designer-explorer-title"]').text()).toBe('프로젝트')
    expect(wrapper.findAll('[role="tab"]')).toHaveLength(0)
    const children = wrapper.get('[data-test="designer-explorer-header"]').element.children
    expect(children[0].getAttribute('data-test')).toBe('designer-explorer-title')
    expect(children[1].getAttribute('data-test')).toBe('designer-left-collapse')
    expect(wrapper.get('[data-test="designer-left-collapse"]').attributes('aria-label')).toBe('좌측 패널 접기')

    await wrapper.get('[data-test="designer-left-collapse"]').trigger('click')
    expect(wrapper.emitted('collapse')).toHaveLength(1)

    await wrapper.setProps({ disabled: true })
    expect(wrapper.get('[data-test="designer-left-collapse"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-test="designer-explorer-header"]').classes()).toContain('is-unavailable')
  })
})
