import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { DocumentWindows, closeAllDocumentWindows } from '@/features/documentWindow'
import { closeAllWorkPlanEditWindows } from '@/features/workPlanWindow'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { mountCardFrame, serveCardLinesOnly } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { VIEWER_SENTENCE, grantDeveloper, grantViewer } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardEditRefused'
import { openedDocumentWindows } from '@testkit/seed/features/designer/inspector/features/memo/memoScreen'
import { placedCard, placedDoc, placedGraph, placedLine, placedNode, PLACED_FLOW } from '@testkit/seed/features/designer/inspector/placedCards'
import { planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

/** The card kinds whose documents tab draws ✎ (the test card's ✎ is its own button, below; the plan has none). */
const CARDS = ['requirement', 'design D', 'research', 'task', 'custom without a document'].map((name) => placedCard(name))
const TASK = placedCard('task').node

beforeEach(async () => {
  resetCapabilities()
  closeAllDocumentWindows()
  closeAllWorkPlanEditWindows()
  serveCardLinesOnly()
  await mountApp(DocumentWindows)
})

const mountFrame = (node: FlowGraphNode): Promise<VueWrapper> => mountCardFrame(node, placedGraph(node))
const rows = (w: VueWrapper) => w.findAll('[data-test="designer-inspector-body"] [data-test="inspector-slot"]')
const edits = (w: VueWrapper) => w.findAll('[data-test="inspector-slot-edit"]')
const onScreen = (id: string) => document.body.querySelector<HTMLElement>(`[data-test="${id}"]`)

describe('a viewer: every card edit button is off with the server’s reason (same screen)', () => {
  it.each(CARDS)('$card: the edit button is disabled with the sentence as its tooltip; a stale press opens no editor', async ({ node }) => {
    grantViewer()
    const w = await mountFrame(node)
    expect(edits(w).length).toBeGreaterThan(0)
    for (const edit of edits(w)) {
      expect(edit.attributes('disabled')).toBeDefined()
      expect(edit.attributes('title')).toBe(VIEWER_SENTENCE.ko)
      await edit.trigger('click')
      ;(edit.element as HTMLButtonElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    }
    await settle()
    expect(openedDocumentWindows()).toEqual([])
    // Reading is untouched: the document icon still opens the document in the viewer.
    const first = rows(w)[0]!
    await first.get('[data-test="inspector-slot-open"]').trigger('click')
    await waitUntil(() => expect(openedDocumentWindows()).toEqual([[first.attributes('data-doc') ?? '', 'view']]))
  })

  it.each(CARDS)('$card: a developer (nothing refused) still edits: the edit button is enabled and opens the editor', async ({ node }) => {
    grantDeveloper()
    const w = await mountFrame(node)
    const editable = rows(w).filter((row) => row.attributes('data-slot') !== 'reflection')
    expect(editable.length).toBeGreaterThan(0)
    for (const row of editable) expect(row.get('[data-test="inspector-slot-edit"]').attributes('disabled')).toBeUndefined()
    if (node.docType === 'T') {
      const reflection = w.get('[data-test="inspector-slot"][data-slot="reflection"]')
      expect(reflection.find('[data-test="inspector-slot-edit"]').exists()).toBe(false)
    }
    const last = editable[editable.length - 1]!
    const edit = last.get('[data-test="inspector-slot-edit"]')
    expect(edit.attributes('disabled')).toBeUndefined()
    expect(edit.attributes('title')).toBe('편집')
    await edit.trigger('click')
    await waitUntil(() => expect(openedDocumentWindows()).toEqual([[last.attributes('data-doc') ?? '', 'edit']]))
  })

  it('no answer from the server yet: nothing is turned off', async () => {
    const w = await mountFrame(TASK)
    expect(edits(w).length).toBeGreaterThan(0)
    for (const edit of edits(w)) expect(edit.attributes('disabled')).toBeUndefined()
  })

  it('the reason follows the language (en · ja) and an answer that changes later (granted: on, taken away: off)', async () => {
    grantViewer()
    const w = await mountFrame(TASK)
    const edit = () => edits(w)[0]!
    expect(edit().attributes('title')).toBe(VIEWER_SENTENCE.ko)
    i18n.global.locale.value = 'en'
    await settle()
    expect(edit().attributes('title')).toBe(VIEWER_SENTENCE.en)
    i18n.global.locale.value = 'ja'
    await settle()
    expect(edit().attributes('title')).toBe(VIEWER_SENTENCE.ja)
    i18n.global.locale.value = 'ko'
    grantDeveloper()
    await settle()
    expect(edit().attributes('disabled')).toBeUndefined()
    grantViewer()
    await settle()
    expect(edit().attributes('disabled')).toBeDefined()
    expect(edit().attributes('title')).toBe(VIEWER_SENTENCE.ko)
  })

  it('the write button of a line without a document is disabled with the sentence and writes nothing', async () => {
    grantViewer()
    const w = await mountFrame(missingReport())
    const write = w.get('[data-test="inspector-slot-action"][data-action="write"]')
    expect(write.attributes('disabled')).toBeDefined()
    expect(write.attributes('title')).toBe(VIEWER_SENTENCE.ko)
    await write.trigger('click')
    ;(write.element as HTMLButtonElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await settle()
    expect(onScreen('slot-write-window')).toBeNull()
  })

  it('the write button is on for a developer', async () => {
    grantDeveloper()
    const w = await mountFrame(missingReport())
    expect(w.get('[data-test="inspector-slot-action"][data-action="write"]').attributes('disabled')).toBeUndefined()
  })

  it('the test card: its edit button (instruction editor) is off with the sentence; a developer has it on', async () => {
    const brief = (w: VueWrapper) => w.get('[data-test="test-card-brief-edit"]')
    const test = placedCard('test').node
    grantViewer()
    const w = await mountFrame(test)
    await waitUntil(() => expect(w.find('[data-test="test-card-brief-edit"]').exists()).toBe(true))
    expect(brief(w).attributes('disabled')).toBeDefined()
    expect(brief(w).attributes('title')).toBe(VIEWER_SENTENCE.ko)
    w.unmount()
    grantDeveloper()
    const dev = await mountFrame(test)
    await waitUntil(() => expect(dev.find('[data-test="test-card-brief-edit"]').exists()).toBe(true))
    expect(brief(dev).attributes('disabled')).toBeUndefined()
  })

  it('the work plan card: its plan window opens locked with the server’s sentence; a developer’s is not locked for permission', async () => {
    apiFake.on('GET /api/v1/documents/:doc/work-plan', apiFake.ok(planReadAnswer({ doc_id: placedDoc('0003', 'WP'), group_id: PLACED_FLOW })))
    const openPlan = async (w: VueWrapper) => {
      await rows(w)[0]!.get('[data-test="inspector-slot-open"]').trigger('click')
      await waitUntil(() => expect(onScreen('wp-edit-body')?.getAttribute('data-phase')).toBe('ready'))
    }
    grantViewer()
    const w = await mountFrame(placedCard('work plan').node)
    await openPlan(w)
    const lock = onScreen('wp-edit-lock')!
    expect([lock.getAttribute('data-reason'), lock.textContent?.trim()]).toEqual(['permission', `🔒${VIEWER_SENTENCE.ko}`])
    w.unmount()
    closeAllWorkPlanEditWindows()
    await settle()
    expect(onScreen('wp-edit-body')).toBeNull()
    grantDeveloper()
    await openPlan(await mountFrame(placedCard('work plan').node))
    expect(onScreen('wp-edit-lock')?.getAttribute('data-reason')).not.toBe('permission')
  })
})

/** A task card whose report line has no document yet. */
function missingReport(): FlowGraphNode {
  return placedNode('gn_t', 'document', 'T', [placedLine('instruction', 'T', placedDoc('0009', 'T'), 'human'), { ...placedLine('report', 'TR', placedDoc('0010', 'TR'), 'run'), docId: null }])
}
