import { beforeEach, describe, expect, it } from 'vitest'
import InspectorRunMenu from '@/features/designer/inspector/parts/InspectorRunMenu.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'

beforeEach(() => {
  installInspectorFeatureMessages()
})

describe('InspectorRunMenu', () => {
  // Stop and re-run live in the top menu bar, so the card menu keeps the run history only.
  it('lists the run history only, disabled with the common reason', async () => {
    const { wrapper } = await mountApp(InspectorRunMenu)
    const items = wrapper.findAll('[role="menuitem"]')
    expect(items.map((item) => item.text())).toEqual(['실행 이력'])
    expect(wrapper.text()).not.toContain('중단')
    expect(wrapper.text()).not.toContain('재실행')
    for (const item of items) {
      expect(item.attributes('disabled')).toBeDefined()
      expect(item.attributes('title')).toBe('아직 연결되지 않음')
    }
  })

  it('words the item in English when the language is English', async () => {
    const { wrapper } = await mountApp(InspectorRunMenu, { locale: 'en' })
    expect(wrapper.findAll('[role="menuitem"]').map((item) => item.text())).toEqual(['Run history'])
  })
})
