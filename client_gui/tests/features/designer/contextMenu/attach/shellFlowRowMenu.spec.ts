/** The ⋯ of a Flow row in the real Designer Shell: the menu of its right click, without selecting or opening the Flow. */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import {
  activeTab, explorerRow, flush, mountShell, mutations, openFlow, selectedRows, serveShell, tabNames,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { closeWithEscape, item, itemTexts, menuEl, rightClick, states } from '@testkit/seed/features/designer/contextMenu/menuDom'

beforeEach(() => {
  serveShell()
})

const more = (w: VueWrapper, label: string) => explorerRow(w, label).get<HTMLButtonElement>('[data-test="project-explorer-flow-menu"]')

describe('Flow row menu button in the Shell', () => {
  it('opens the same menu as a right click and leaves the selection and the open tabs as they were', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    const before = [selectedRows(w), tabNames(w), activeTab(w)]
    expect(before[0]).toEqual(['Canvas'])
    rightClick(explorerRow(w, 'Designer v0.2').element)
    await flush()
    const byRightClick = [itemTexts(), states()]
    expect(byRightClick[0]).toHaveLength(4)
    await closeWithEscape()
    expect(menuEl()).toBeNull()

    await more(w, 'Designer v0.2').trigger('click')
    await flush()
    expect([itemTexts(), states()]).toEqual(byRightClick)
    expect([selectedRows(w), tabNames(w), activeTab(w)]).toEqual(before)
    await closeWithEscape()
    await more(w, 'Designer v0.2').trigger('dblclick')
    await flush()
    expect(tabNames(w)).toEqual(before[1])
    expect(mutations()).toEqual([])
  })

  it('its items act on the pressed Flow', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await more(w, 'Designer v0.2').trigger('click')
    await flush()
    item('flow.rename').click()
    await flush()
    expect(document.querySelector<HTMLInputElement>('[data-test="dma-input"]')!.value).toBe('Designer v0.2')
    expect(selectedRows(w)).toEqual(['Canvas'])
  })
})
