import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'

const render = (data: Record<string, unknown>) =>
  mountApp(FlowNodeCard, {
    props: { id: 'n1', data: { kind: 'task', title: 'Card', selected: false, state: null, ...data } },
    stubs: commonStubs,
  }).then(({ wrapper }) => wrapper)
const doc = (docId: string, report = false) => ({ docId, docType: report ? 'TR' : 'T', title: docId, ownerSlot: report ? 'report' : 'instruction', report })
const t = (key: string) => i18n.global.t(key)

beforeEach(() => {
  installInspectorFeatureMessages()
})

describe('card layout: head-row integration and not-handed-over icons', () => {
  it.each(['pending', 'integrating', 'failed'])('draws %s as a named head-row icon, not a text chip', async integration => {
    const w = await render({ integration })
    const mark = w.get('.flow-node-head [data-test="designer-canvas-node-integration"]')
    // A waiting merge (hourglass) names what it waits for: its turn when no card is named.
    const label = integration === 'pending' ? t('gui.designer.center.integration.waiting_turn') : t(`gui.designer.center.integration.${integration}`)
    expect(mark.attributes('role')).toBe('img')
    expect(mark.attributes('aria-label')).toBe(label)
    expect(mark.attributes('title')).toBe(label)
    expect(mark.find('svg path').exists()).toBe(true)
    expect(w.find('.flow-node-body [data-test="designer-canvas-node-integration"]').exists()).toBe(false)
    expect(w.findAll('.flow-node-footer button')).toHaveLength(0)
  })

  it('draws the three integration glyphs apart and the failed merge differently from the error state glyph', async () => {
    const paths: string[] = []
    for (const integration of ['pending', 'integrating', 'failed']) {
      const w = await render({ integration })
      paths.push(w.get('[data-test="designer-canvas-node-integration"] path').attributes('d'))
    }
    expect(new Set(paths).size).toBe(3)
    const error = (await render({ state: 'blocked' })).get('[data-test="designer-canvas-node-state"] path').attributes('d')
    expect(paths[2]).not.toBe(error)
  })

  it('adds the sentence of a failed syntax check to the name of the failed merge mark', async () => {
    const mark = (await render({ integration: 'failed', verificationFailed: true })).get('[data-test="designer-canvas-node-integration"]')
    expect(mark.attributes('title')).toBe(`${t('gui.designer.center.integration.failed')} · ${t('gui.designer.center.integration.verification_failed')}`)
    expect(mark.attributes('aria-label')).toBe(mark.attributes('title'))
  })

  it('puts the not-handed-over mark in the head row with its count and sentence as its name', async () => {
    const mark = (await render({ uncarried: { attempts: 1, files: 3, unknown: false } })).get('.flow-node-head [data-test="designer-canvas-node-uncarried"]')
    expect(mark.attributes('role')).toBe('img')
    expect(mark.attributes('aria-label')).toMatch(/^미인계 3 · /)
    expect(mark.attributes('title')).toBe(mark.attributes('aria-label'))
  })
})

describe('card layout: footer buttons', () => {
  it('puts the merge conflict icon button at the footer end after the documents, even on a card without documents', async () => {
    const w = await render({ integration: 'conflict', documents: [doc('a'), doc('b', true)] })
    const footer = w.get('.flow-node-footer')
    const buttons = footer.findAll('button')
    expect(buttons.map(b => b.attributes('data-test'))).toEqual(['designer-canvas-node-document', 'designer-canvas-node-document', 'designer-canvas-node-conflict'])
    const conflict = footer.get('[data-test="designer-canvas-node-conflict"]')
    expect(conflict.text()).toBe('')
    expect(conflict.attributes('aria-label')).toBe(`${t('gui.designer.center.integration.conflict')} · ${t('gui.designer.center.integration.open_conflict')}`)
    expect(conflict.attributes('title')).toBe(conflict.attributes('aria-label'))
    // The head carries the red conflict mark too (shown only), and the card a red ring.
    const mark = w.get('.flow-node-head [data-test="designer-canvas-node-integration"]')
    expect(mark.attributes('data-integration')).toBe('conflict')
    expect(mark.classes()).toContain('flow-node-mark--danger')
    expect(mark.attributes('title')).toBe(conflict.attributes('aria-label'))
    expect(w.get('[data-test="designer-canvas-node"]').classes()).toContain('has-conflict')
    await conflict.trigger('click')
    expect(w.emitted('conflict')).toEqual([['n1']])
    const bare = await render({ integration: 'conflict' })
    expect(bare.get('.flow-node-footer [data-test="designer-canvas-node-conflict"]').exists()).toBe(true)
  })

  it('draws the approve button as an icon button named approve, and a blocked one is disabled and names its reason', async () => {
    const gateState = { key: 'waiting_confirm', labelKey: 'gui.designer.center.card_states.waiting_confirm', tone: 'warning', reason: null }
    const w = await render({ kind: 'approval', gateState, approvable: true })
    const approve = w.get('.flow-node-footer [data-test="designer-canvas-node-approve"]')
    expect(approve.text()).toBe('')
    expect(approve.find('svg path').exists()).toBe(true)
    expect(approve.attributes('aria-label')).toBe(t('gui.inspector.gateCard.confirm'))
    expect(approve.attributes('title')).toBe(t('gui.inspector.gateCard.confirm'))
    await approve.trigger('click')
    expect(w.emitted('approve')).toEqual([['n1']])
    const reason = 'gui.designer.center.integration.open_conflict'
    const blocked = (await render({ kind: 'approval', gateState, approvable: true, approvalBlocked: true, approvalReason: reason })).get('[data-test="designer-canvas-node-approve"]')
    expect(blocked.attributes('disabled')).toBeDefined()
    expect(blocked.attributes('aria-label')).toBe(`${t('gui.inspector.gateCard.confirm')} · ${t(reason)}`)
  })

  it('keeps the footer strip of a card with nothing to press, empty', async () => {
    for (const data of [{}, { approvable: true }, { uncarried: { attempts: 1, files: 1, unknown: false }, integration: 'pending' }]) {
      const w = await render(data)
      expect(w.findAll('.flow-node-footer')).toHaveLength(1)
      expect(w.findAll('.flow-node-footer button')).toHaveLength(0)
      expect(w.get('.flow-node-footer').text()).toBe('')
    }
  })
})
