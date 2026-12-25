import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import {
  FLOW_TAB_COMPACT_IDS_STORAGE_KEY,
  LEGACY_FLOW_TAB_COMPACT_STORAGE_KEY,
  readCompactFlowIds,
  shortTabName,
  writeCompactFlowIds,
} from '@/features/designer/center/flowTabCompact'
import { buttonOf, mountStrip, tabOf } from '@testkit/seed/features/designer/center/flowTabStripFixtures'

const A = 'flowgate.v02test.0037'
const B = 'flowgate.v02test.0088'
const L = 'local-draft'
const tabs = [{ flowId: A, name: '남은 편의성' }, { flowId: B, name: '탭 공간 절약' }, { flowId: L, name: '아주 긴 새 플로우 이름' }]

const mountCompact = (props: Record<string, unknown> = {}) => mountStrip({ tabs, activeFlowId: A, ...props })
const compactIdsOf = (w: VueWrapper) => w.findAll('[data-test="designer-flow-tab"].is-compact').map((el) => el.attributes('data-flow-id'))
const stored = () => localStorage.getItem(FLOW_TAB_COMPACT_IDS_STORAGE_KEY)

describe('flowTabCompact', () => {
  it('shortens a name to 6 letters with …, keeps a short one, and counts whole characters', () => {
    expect(shortTabName('아주 긴 새 플로우 이름')).toBe('아주 긴 새…')
    expect(shortTabName('새 플로우')).toBe('새 플로우')
    expect(shortTabName('abcdef')).toBe('abcdef')
    expect(shortTabName('𠮷𠮷𠮷𠮷𠮷𠮷𠮷')).toBe('𠮷𠮷𠮷𠮷𠮷𠮷…')
  })

  it('remembers the folded flowIds in localStorage as a JSON array', () => {
    expect(readCompactFlowIds()).toEqual([])
    writeCompactFlowIds([B, L, B])
    expect(JSON.parse(stored()!)).toEqual([B, L])
    expect(readCompactFlowIds()).toEqual([B, L])
    writeCompactFlowIds([])
    expect(stored()).toBeNull()
    expect(readCompactFlowIds()).toEqual([])
  })

  it('reads a damaged value as none folded', () => {
    localStorage.setItem(FLOW_TAB_COMPACT_IDS_STORAGE_KEY, '{not json')
    expect(readCompactFlowIds()).toEqual([])
    localStorage.setItem(FLOW_TAB_COMPACT_IDS_STORAGE_KEY, '"x"')
    expect(readCompactFlowIds()).toEqual([])
    localStorage.setItem(FLOW_TAB_COMPACT_IDS_STORAGE_KEY, JSON.stringify([B, 3, null, '', B]))
    expect(readCompactFlowIds()).toEqual([B])
  })

  it('does not read the old strip-wide key and removes it on load', () => {
    localStorage.setItem(LEGACY_FLOW_TAB_COMPACT_STORAGE_KEY, '1')
    expect(readCompactFlowIds()).toEqual([])
    expect(localStorage.getItem(LEGACY_FLOW_TAB_COMPACT_STORAGE_KEY)).toBeNull()
  })
})

describe('Flow tab strip compact mode per tab', () => {
  it('a double click folds that tab only; the others stay; again unfolds that tab only', async () => {
    const w = await mountCompact()
    expect(compactIdsOf(w)).toEqual([])
    await buttonOf(w, B).trigger('dblclick')
    expect(compactIdsOf(w)).toEqual([B])
    expect(buttonOf(w, A).text()).toMatch(/^F37\s*남은 편의성$/)
    expect(buttonOf(w, L).text()).toBe('아주 긴 새 플로우 이름')
    // the strip itself carries no strip-wide mode any more
    expect(w.get('[data-test="designer-flow-tabs"]').classes()).not.toContain('is-compact')
    expect(w.get('[data-test="designer-flow-tabs"]').attributes('data-compact')).toBeUndefined()
    await buttonOf(w, L).trigger('dblclick')
    expect(compactIdsOf(w)).toEqual([B, L])
    await buttonOf(w, B).trigger('dblclick')
    expect(compactIdsOf(w)).toEqual([L])
    expect(buttonOf(w, B).text()).toMatch(/^F88\s*탭 공간 절약$/)
  })

  it('a folded tab shows marks + number (or the first letters without a number); the full name stays for screen readers', async () => {
    const w = await mountCompact({ runStates: { [B]: 'running' }, chatStates: { [B]: true } })
    await buttonOf(w, B).trigger('dblclick')
    await buttonOf(w, L).trigger('dblclick')
    const b = buttonOf(w, B)
    const kids = [...b.element.children].map((el) => el.getAttribute('data-test'))
    expect(kids).toEqual(['designer-flow-tab-run', 'designer-flow-tab-chat', 'designer-flow-tab-no', 'designer-flow-tab-name-hidden'])
    expect(b.get('[data-test="designer-flow-tab-no"]').text()).toBe('F88')
    expect(b.get('[data-test="designer-flow-tab-name-hidden"]').text()).toBe('탭 공간 절약')
    expect(b.attributes('title')).toBe('F88 · 탭 공간 절약')
    const l = buttonOf(w, L)
    expect(l.find('[data-test="designer-flow-tab-no"]').exists()).toBe(false)
    expect(l.get('[data-test="designer-flow-tab-short"]').text()).toBe('아주 긴 새…')
    expect(l.get('[data-test="designer-flow-tab-short"]').attributes('aria-hidden')).toBe('true')
    expect(l.get('[data-test="designer-flow-tab-name-hidden"]').text()).toBe('아주 긴 새 플로우 이름')
    expect(l.attributes('title')).toBe('아주 긴 새 플로우 이름')
    // the unfolded active tab keeps its name
    expect(buttonOf(w, A).find('[data-test="designer-flow-tab-name-hidden"]').exists()).toBe(false)
  })

  it('a folded tab stays folded while active (the active underline tells it apart); others do not change', async () => {
    const w = await mountCompact()
    await buttonOf(w, A).trigger('dblclick')
    expect(tabOf(w, A).classes()).toEqual(expect.arrayContaining(['is-active', 'is-compact']))
    expect(buttonOf(w, A).get('[data-test="designer-flow-tab-no"]').text()).toBe('F37')
    expect(buttonOf(w, A).get('[data-test="designer-flow-tab-name-hidden"]').text()).toBe('남은 편의성')
    expect(buttonOf(w, A).attributes('title')).toBe('F37 · 남은 편의성')
    await buttonOf(w, B).trigger('click')
    expect(w.emitted('activate')?.at(-1)).toEqual([B])
    await w.setProps({ activeFlowId: B })
    expect(compactIdsOf(w)).toEqual([A])
    expect(buttonOf(w, B).text()).toMatch(/^F88\s*탭 공간 절약$/)
  })

  it('keeps the folded tabs across a reload (a new mount reads them back) and ignores the old key', async () => {
    localStorage.setItem(LEGACY_FLOW_TAB_COMPACT_STORAGE_KEY, '1')
    let w = await mountCompact()
    expect(compactIdsOf(w)).toEqual([])
    expect(localStorage.getItem(LEGACY_FLOW_TAB_COMPACT_STORAGE_KEY)).toBeNull()
    await buttonOf(w, B).trigger('dblclick')
    expect(JSON.parse(stored()!)).toEqual([B])
    w.unmount()
    w = await mountCompact()
    expect(compactIdsOf(w)).toEqual([B])
    await buttonOf(w, B).trigger('dblclick')
    expect(stored()).toBeNull()
  })

  it('a double click on × does not fold; clicks still activate and × still closes', async () => {
    const w = await mountCompact()
    const close = tabOf(w, B).get('[data-test="designer-flow-tab-close"]')
    await close.trigger('dblclick')
    expect(compactIdsOf(w)).toEqual([])
    await close.trigger('click')
    expect(w.emitted('close')?.at(-1)).toEqual([B])
    await buttonOf(w, B).trigger('click')
    expect(w.emitted('activate')?.at(-1)).toEqual([B])
  })

  it('inside a subflow its name folds and unfolds the tab; the Flow name, number or short name only leaves', async () => {
    const w = await mountCompact({ subflow: { title: '결제 화면' } })
    const path = () => w.get('[data-test="designer-flow-tab-subflow"]')
    const doubleClick = async (id: string, onFirst: Record<string, unknown> = {}) => {
      const send = (type: string, detail: number) => buttonOf(w, id).element.dispatchEvent(new MouseEvent(type, { bubbles: true, detail }))
      send('click', 1)
      await w.setProps(onFirst)
      send('click', 2)
      send('dblclick', 2)
      await nextTick()
    }
    await path().trigger('dblclick')
    expect(compactIdsOf(w)).toEqual([A])
    expect(path().text()).toContain('결제 화면')
    expect(buttonOf(w, A).attributes('data-subflow-drop')).toBe('')
    await path().trigger('dblclick')
    expect(compactIdsOf(w)).toEqual([])
    expect(w.emitted('open-main')).toBeUndefined()

    await doubleClick(A, { subflow: null })
    expect([w.emitted('open-main'), compactIdsOf(w)]).toEqual([[[A]], []])
    // The main Canvas is shown now: the double click folds as ever.
    await doubleClick(A)
    expect(compactIdsOf(w)).toEqual([A])

    // A tab without a number, folded; the double click that activates it does not leave the subflow it shows.
    await doubleClick(L, { activeFlowId: L, subflow: { title: '결제 화면' } })
    expect([w.emitted('open-main')!.length, compactIdsOf(w)]).toEqual([1, [A, L]])
    expect(buttonOf(w, L).get('[data-test="designer-flow-tab-short"]').text()).toBe('아주 긴 새…')
    await buttonOf(w, L).trigger('click')
    expect(w.emitted('open-main')!.at(-1)).toEqual([L])
  })

  it('keeps a close button on the active tab and on folded tabs', async () => {
    const w = await mountCompact()
    await buttonOf(w, A).trigger('dblclick')
    await buttonOf(w, B).trigger('dblclick')
    expect(w.findAll('[data-test="designer-flow-tab"] .flow-tab-close')).toHaveLength(3)
  })
})
