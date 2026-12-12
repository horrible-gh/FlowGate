// The case draft keeps what its window does not show (every hidden field, the null fields and the other cases); the brief
// window saves its text only and keeps its draft across a close; a refused or uncertain brief save never reads as saved;
// and the windows' titles, ids and bars follow the document windows' rules.
import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { toTestSpecView } from '@/features/document'
import { caseDraft, mergeCase, scenarioSnapshot } from '@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel'
import { apiFake } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { fullCases, fullCasePayloads, setView, testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { TS_DOC } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { DocumentWindows, closeAllDocumentWindows, documentWindowList, openDocumentWindow } from '@/features/documentWindow'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import { mountApp } from '@testkit/mount/mountApp'
import { signedIn } from '@testkit/network/signedIn'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { waitUntil } from '@testkit/time/waitUntil'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let server: WindowServer
let ui: WindowsUi

beforeEach(() => {
  fakeClock()
  server = testCardWindowServer()
  ui = windowsUi()
})
afterEach(() => { ui.dispose(); closeAllDocumentWindows() })

/** The POST paths of the card document API sent since the test began, after `/document/` (`test-brief/revisions`, …). */
const documentPosts = () => apiFake.requests
  .filter((request) => request.method === 'POST' && request.path.includes('/document/'))
  .map((request) => request.path.slice(request.path.indexOf('/document/') + '/document/'.length))

describe('the case draft keeps what its window does not show', () => {
  it('merges only the selected case and retains every hidden field, null and other case', () => {
    const cases = toTestSpecView(server.views.get(TS_DOC)!).details!.cases
    const draft = caseDraft(cases[0], cases, 'Keep H1')
    draft.title = 'Edited'; draft.procedure = 'Updated'
    const payload = mergeCase(cases, draft)
    expect(payload[0]).toEqual({ ...fullCasePayloads()[0], title: 'Edited', procedure: 'Updated' })
    expect(payload[1]).toEqual(fullCasePayloads()[1]); expect(payload[0].content).toBe('R §1')
  })

  it('preserves the legacy external checker and required flag while changing a case check', () => {
    setView(server, { cases: fullCases().map((c) => ({ ...c, execution_mode: 'external' })) })
    const cases = toTestSpecView(server.views.get(TS_DOC)!).details!.cases, draft = caseDraft(cases[0], cases, 'Keep H1')
    draft.title = 'Edited'
    expect(mergeCase(cases, draft)[0]).toMatchObject({ check: 'manual', checker: 'external', required: true, automation_ref: fullCases()[0].automation_ref })
    draft.check = 'code'; draft.run_command = 'node --test tests/sort.test.mjs'
    expect(mergeCase(cases, draft)[0]).toMatchObject({ check: 'code', checker: null, required: true, automation_ref: null, run_command: 'node --test tests/sort.test.mjs' })
  })

  it('a hidden field or title change changes the original snapshot', () => {
    const cases = toTestSpecView(server.views.get(TS_DOC)!).details!.cases
    const snapshot = scenarioSnapshot(cases, 'Keep H1')
    expect(scenarioSnapshot(cases, 'Other H1')).not.toBe(snapshot)
    expect(scenarioSnapshot([{ ...cases[0], fields: { ...cases[0].fields, testAssets: 'new' } }, cases[1]], 'Keep H1')).not.toBe(snapshot)
  })
})

// F81-30: the brief is an ordinary document on slot brief, opened in the same document editor as other card lines.
const BRIEF = 'doc_brief'
let briefStore: DocumentWindowStore
const briefCard = { ...cardContext(BRIEF), ownerSlot: 'brief' as const }
const documentControl = (name: string) => document.body.querySelector<HTMLElement>('[data-test="' + name + '"]')!
async function clickDocument(name: string) {
  documentControl(name).dispatchEvent(new MouseEvent('click', { bubbles: true })); await settle(3)
}
async function typeBrief(value: string) {
  const area = documentControl('document-window-textarea') as HTMLTextAreaElement
  area.value = value; area.dispatchEvent(new Event('input', { bubbles: true })); await settle(3)
}
async function openBrief() {
  signedIn({ username: 'worker', admin: false })
  closeAllDocumentWindows()
  briefStore = documentWindowStore()
  briefStore.record(BRIEF, { type_code: 'T', title: '지시서', status: 'open', doc_review_status: null })
  briefStore.files.set(BRIEF, '')
  await mountApp(DocumentWindows)
  openDocumentWindow(BRIEF, 'edit', { card: briefCard })
  await waitUntil(() => !!documentControl('document-window-textarea'))
  await settle(3)
}

describe('the brief document editor saves its text only', () => {
  it('saves the instruction through the brief slot revision without starting AI writing', async () => {
    await openBrief()
    await typeBrief('abc')
    expect(documentControl('document-window-save').hasAttribute('disabled')).toBe(false)
    await clickDocument('document-window-save')
    expect(briefStore.saves()).toEqual([[BRIEF, 'abc']])
    expect(documentPosts()).toEqual(['revisions'])
    expect(apiFake.requests.filter(r => r.method === 'POST' && r.path.includes('/slots/brief/document/revisions'))).toHaveLength(1)
    expect(documentWindowList()[0]).toMatchObject({ docId: BRIEF, mode: 'view', card: { ownerSlot: 'brief' } })
    openDocumentWindow(BRIEF, 'edit', { card: briefCard })
    await waitUntil(() => !!documentControl('document-window-textarea'))
    await settle(3)
    expect((documentControl('document-window-textarea') as HTMLTextAreaElement).value).toBe('abc')
    expect(server.saved('spec')).toHaveLength(0)
  })

  it('retains the editor draft while a minimized brief window is restored', async () => {
    await openBrief(); await typeBrief('Retained')
    const panel = documentControl('document-window').closest('.ui-modeless-panel')!
    const title = panel.querySelector<HTMLElement>('.ui-modeless-titlebar')!
    title.dispatchEvent(new MouseEvent('mousedown', { clientX: 180, clientY: 150, bubbles: true }))
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 230, clientY: 190 }))
    document.dispatchEvent(new MouseEvent('mouseup')); await settle(2)
    const position = panel.getAttribute('style')
    panel.querySelector<HTMLElement>('[data-modeless-action="minimize"]')!.click(); await settle(3)
    expect(documentWindowList()[0]?.minimized).toBe(true)
    openDocumentWindow(BRIEF, 'edit', { card: briefCard }); await settle(3)
    expect(documentWindowList()).toHaveLength(1)
    expect(documentWindowList()[0]?.minimized).toBe(false)
    expect((documentControl('document-window-textarea') as HTMLTextAreaElement).value).toBe('Retained')
    expect(panel.getAttribute('style')?.match(/left: [^;]+/)?.[0]).toBe(position?.match(/left: [^;]+/)?.[0])
  })
})

describe('a brief save is never reported as saved when it is refused or uncertain', () => {
  it('keeps a refused instruction draft open and never reports it saved', async () => {
    await openBrief()
    briefStore.saveFailures.push({ isAxiosError: true, response: { status: 409, data: { ok: false, error: { code: 'revision_conflict', params: {} } } } })
    await typeBrief('keep my draft'); await clickDocument('document-window-save')
    await waitUntil(() => !!documentControl('document-window-conflict'))
    expect(documentWindowList()[0]?.mode).toBe('edit')
    expect((documentControl('document-window-textarea') as HTMLTextAreaElement).value).toBe('keep my draft')
    expect(briefStore.files.get(BRIEF)).toBe('')
    expect(documentPosts()).toEqual(['revisions'])
    expect(briefStore.cards.calls).toHaveLength(1)
  })

  it('a resent uncertain brief save keeps the newer draft and uses a new key for its next intent', async () => {
    const clock = fakeClock()
    await openBrief()
    briefStore.saveFailures.push({ isAxiosError: true })
    await typeBrief('A'); await clickDocument('document-window-save')
    await waitUntil(() => documentControl('document-window-save-error')?.getAttribute('data-key') === 'network')
    await typeBrief('B'); await clickDocument('document-window-save')
    expect(briefStore.cards.calls).toHaveLength(2)
    expect(briefStore.cards.calls[1]).toEqual(briefStore.cards.calls[0])
    expect(briefStore.files.get(BRIEF)).toBe('A')
    expect(documentWindowList()[0]?.mode).toBe('edit')
    expect((documentControl('document-window-textarea') as HTMLTextAreaElement).value).toBe('B')
    await restoreConnection(clock)
    await clickDocument('document-window-save')
    expect(briefStore.cards.calls).toHaveLength(3)
    expect(briefStore.cards.calls[2]).toMatchObject({ content: 'B', expectedRevision: briefStore.cards.calls[0]!.expectedRevision + 1 })
    expect(briefStore.cards.calls[2]!.idempotencyKey).not.toBe(briefStore.cards.calls[0]!.idempotencyKey)
    expect(briefStore.files.get(BRIEF)).toBe('B')
  })
})

describe('the test card windows follow the existing window rules', () => {
  const heading = (w: VueWrapper) => w.get('.ui-modeless-title')
  it('the scenario window header names Scenario without the TS code; ids use the identifier type and ✎ is an icon button', async () => {
    const w = await ui.render(['scenario'])
    expect(heading(w).text()).toBe('시나리오')
    expect(heading(w).find('.mark').exists()).toBe(false)
    expect(w.get('[data-case="TC-1"] .tsl-id').text()).toBe('TC-1')
    expect(w.find('[data-case="TC-1"] .mono').exists()).toBe(false)
    const edit = w.get('[data-case="TC-1"] [data-test="test-scenario-open"]')
    expect(edit.element.tagName).toBe('BUTTON'); expect(edit.attributes('title')).toBe('TC-1 열기'); expect(edit.text()).toBe('✎')
  })

  it('the case window header is the kind, then the case once (id · title, muted), without the TC mark', async () => {
    const w = await ui.render(['case'])
    expect(heading(w).get('.heading-kind').text()).toBe('케이스')
    expect(heading(w).get('[data-test="case-window-id"]').text()).toBe('TC-1 · Sort')
    expect(heading(w).get('[data-test="case-window-id"]').classes()).toContain('heading-case')
    expect(heading(w).find('.mark').exists()).toBe(false)
    expect(heading(w).text()).not.toContain('—')
    expect(heading(w).text().match(/TC-1/g)).toHaveLength(1)
  })

  it("the case window bar is the card memo window's: [Invoke AI] robot, [Delete] · [Save] · [Close] at the right end", async () => {
    const w = await ui.render(['case'])
    const bar = w.get('.case-bar')
    expect(bar.findAll('[data-test]').map((b) => b.attributes('data-test'))).toEqual(['case-delete', 'case-save', 'case-close'])
    expect(bar.find('[data-test="case-rewrite"]').exists()).toBe(false)
    expect(bar.get('[data-test="case-delete"]').classes()).toEqual(expect.arrayContaining(['ui-btn--secondary', 'case-delete']))
    expect(bar.get('[data-test="case-save"]').classes()).toContain('ui-btn--primary')
    expect(bar.get('[data-test="case-close"]').classes()).toContain('ui-btn--secondary')
    await bar.get('[data-test="case-close"]').trigger('click')
    expect(ui.session().windows.case.open).toBe(false)
  })

  it('a new case has no delete or AI button in its bar', async () => {
    const w = await ui.render(['case'])
    ui.session().closeWindow('case'); ui.session().openWindow('case', '__new__'); await settle(3)
    expect(w.get('.case-bar').findAll('[data-test]').map((b) => b.attributes('data-test'))).toEqual(['case-save', 'case-close'])
  })

  it("the scenario window: no number before Case, and its whole rewrite is the cards' robot button", async () => {
    const w = await ui.render(['scenario'])
    expect(w.get('.scenario > h3').text()).not.toContain('①')
    expect(w.get('.scenario > h3').text().startsWith('케이스')).toBe(true)
    const rewrite = w.get('[data-test="scenario-rewrite"]')
    expect(rewrite.attributes('data-icon')).toBe('robot'); expect(rewrite.attributes('aria-label')).toBe('전체 다시 작성')
  })

  it('the brief opens the normal document editor with Cancel Save and Close', async () => {
    await openBrief()
    expect(documentControl('document-window-title').textContent).toBe('지시서')
    expect(documentControl('document-window-textarea').tagName).toBe('TEXTAREA')
    const bar = documentControl('document-window-save').parentElement!
    expect([...bar.querySelectorAll('button')].map(b => b.getAttribute('data-test'))).toEqual(['document-window-cancel', 'document-window-save', 'document-window-close'])
    expect(documentControl('document-window-save').classList.contains('ui-btn--primary')).toBe(true)
    expect(documentControl('document-window-close').classList.contains('ui-btn--secondary')).toBe(true)
    expect(documentControl('document-window-save-error')).toBeNull()
  })

  it('asks before discarding an unsaved brief and keeps the draft when editing continues', async () => {
    await openBrief(); await typeBrief('Changed')
    await clickDocument('document-window-close')
    const buttons = document.body.querySelectorAll<HTMLElement>('.ui-confirm-actions .ui-btn')
    expect(buttons).toHaveLength(2)
    buttons[0]!.click(); await settle(3)
    expect(documentWindowList()[0]?.mode).toBe('edit')
    expect((documentControl('document-window-textarea') as HTMLTextAreaElement).value).toBe('Changed')
    expect(briefStore.cards.calls).toHaveLength(0)
    expect(briefStore.files.get(BRIEF)).toBe('')
  })
})
