import { describe, expect, it } from 'vitest'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import type { FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import { flowNodeKindView } from '@/features/palette/flowNodeKinds'
import InspectorHeader from '@/features/designer/inspector/InspectorHeader.vue'
import { DEFAULT_PALETTE_ITEMS } from '@/features/palette/paletteCatalog'
import { paletteIconPath } from '@/features/palette/paletteIcons'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

// The confirm card is drawn the same in the Palette, on the Canvas and in the Inspector; its kind key stays `approval`.
installInspectorFeatureMessages()
const LOCALES = [
  ['ko', ko, '확인'],
  ['en', en, 'Confirm'],
  ['ja', ja, '確認'],
] as const

const confirmItem = DEFAULT_PALETTE_ITEMS.find((i) => i.id === 'confirm')!

describe('confirm card display is the same in the Palette, the Canvas card and the Inspector', () => {
  it('the Canvas / Inspector kind takes the Palette confirm card’s user glyph, not the shield', () => {
    expect(confirmItem.nodeKind).toBe('approval')
    expect(confirmItem.icon).toBe('user')
    const view = flowNodeKindView('approval')
    expect(view.key).toBe('approval')
    expect(view.icon).toBe(paletteIconPath('user'))
    expect(view.icon).not.toBe(paletteIconPath('shield'))
  })

  it.each(LOCALES)('%s: the Palette, the Canvas card and the Inspector header all name it the same', async (locale, messages, name) => {
    expect((messages as any).designer.palette.items.confirm).toBe(name)
    expect((messages as any).designer.center.node_kinds.approval).toBe(name)
    const data: FlowGateNodeData = { kind: 'approval', docType: null, title: '', state: 'draft', selected: false }
    const { wrapper: card } = await mountApp(FlowNodeCard, { props: { id: 'gate:1', data }, stubs: { Handle: true }, locale })
    const target = { ...targetOf(SELECTIONS.sequence), nodeKind: 'approval', docType: null }
    const { wrapper: header } = await mountApp(InspectorHeader, { props: { target }, locale })
    expect(card.get('[data-test="designer-canvas-node-kind"]').text()).toBe(name)
    expect(header.get('[data-test="designer-inspector-kind"]').text()).toBe(name)
    const glyph = paletteIconPath('user')
    expect(card.get('.flow-node-icon path').attributes('d')).toBe(glyph)
    expect(header.get('.inspector-header-icon path').attributes('d')).toBe(glyph)
    expect(card.get('[data-test="designer-canvas-node"]').attributes('data-kind')).toBe('approval')
  })

  it('the other card kinds keep their glyph and name', () => {
    expect(flowNodeKindView('task').labelKey).toBe('gui.designer.center.node_kinds.task')
    expect(flowNodeKindView('task').icon).toBe('M14 6l4 4l-8 8H6v-4l8-8z M12 8l4 4')
    expect(ko.designer.center.node_kinds.task).toBe('작업')
  })
})
