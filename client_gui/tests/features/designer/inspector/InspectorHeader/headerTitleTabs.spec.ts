import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { setPanes } from '@/core/overlay/panes'
import { INSPECTOR_HOST } from '@/features/designer/inspector/inspectorHost'
import InspectorHeader from '@/features/designer/inspector/InspectorHeader.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { settle } from '@testkit/time/settle'

const INPUT = '[data-test="designer-inspector-title-input"]'
const OPEN = ['designer', 'settings']

let tab: HTMLElement
let elsewhere: HTMLElement

beforeEach(() => {
  // A taskbar tab (its slot carries the mark, see DesignerTaskbar.vue) and any other place of the page.
  tab = document.createElement('span')
  tab.setAttribute('data-pane-switch', '')
  tab.append(document.createElement('button'))
  elsewhere = document.createElement('div')
  document.body.append(tab, elsewhere)
  setPanes('designer', OPEN)
})

afterEach(() => {
  setPanes(null)
  tab.remove()
  elsewhere.remove()
})

const press = async (at: Element) => {
  at.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true }))
  await settle()
}

async function typeTitle(): Promise<VueWrapper> {
  const { wrapper } = await mountApp(InspectorHeader, {
    props: { target: { ...targetOf(SELECTIONS.sequence), canEditTitle: true } },
    provide: { [INSPECTOR_HOST as symbol]: { request: () => undefined, saveTitle: async () => ({ ok: true }) } },
  })
  await wrapper.get('[data-test="designer-inspector-title"]').trigger('click')
  await settle()
  await wrapper.get(INPUT).setValue('고치던 제목')
  return wrapper
}

describe('InspectorHeader title edit and the workspace tabs', () => {
  it('keeps the typed title when another tab is pressed, used and left again', async () => {
    const wrapper = await typeTitle()
    await press(tab.firstElementChild!)
    setPanes('settings', OPEN)
    await press(elsewhere)
    await press(tab.firstElementChild!)
    setPanes('designer', OPEN)
    await settle()
    expect((wrapper.get(INPUT).element as HTMLInputElement).value).toBe('고치던 제목')
  })

  it('still cancels on a press elsewhere in the Designer', async () => {
    const wrapper = await typeTitle()
    await press(elsewhere)
    expect(wrapper.find(INPUT).exists()).toBe(false)
  })
})
