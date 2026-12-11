// The case draft keeps what its window does not show (every hidden field, the null fields and the other cases); the brief
// window saves its text only and keeps its draft across a close; a refused or uncertain brief save never reads as saved;
// and the windows' titles, ids and bars follow the document windows' rules.
import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { toTestSpecView } from '@/features/document'
import { caseDraft, mergeCase, scenarioSnapshot } from '@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { fullCases, setView, testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { TS_DOC } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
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
afterEach(() => ui.dispose())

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
    expect(payload[0]).toEqual({ ...fullCases()[0], title: 'Edited', procedure: 'Updated' })
    expect(payload[1]).toEqual(fullCases()[1]); expect(payload[0].precondition).toBeNull()
  })

  it('preserves existing external modes and required unless explicitly changed', () => {
    setView(server, { cases: fullCases().map((c) => ({ ...c, execution_mode: 'external' })) })
    const cases = toTestSpecView(server.views.get(TS_DOC)!).details!.cases, draft = caseDraft(cases[0], cases, 'Keep H1')
    draft.title = 'Edited'
    expect(mergeCase(cases, draft)[0]).toMatchObject({ execution_mode: 'external', required: true, automation_ref: fullCases()[0].automation_ref })
    draft.execution_mode = 'manual'; draft.required = false
    expect(mergeCase(cases, draft)[0]).toMatchObject({ execution_mode: 'manual', required: false, automation_ref: fullCases()[0].automation_ref })
  })

  it('a hidden field or title change changes the original snapshot', () => {
    const cases = toTestSpecView(server.views.get(TS_DOC)!).details!.cases
    const snapshot = scenarioSnapshot(cases, 'Keep H1')
    expect(scenarioSnapshot(cases, 'Other H1')).not.toBe(snapshot)
    expect(scenarioSnapshot([{ ...cases[0], fields: { ...cases[0].fields, testAssets: 'new' } }, cases[1]], 'Keep H1')).not.toBe(snapshot)
  })
})

describe('the brief window saves its text only', () => {
  // The brief window only saves: no writer AI name, no length line, no rewrite button.
  it('saves the instruction through the test-brief revision and starts no AI writing', async () => {
    const w = await ui.render(['brief'])
    expect(w.text()).not.toContain('Writer AI'); expect(w.find('[data-test="brief-count"]').exists()).toBe(false)
    expect(w.find('[data-test="brief-rewrite"]').exists()).toBe(false)
    await w.get('[data-test="brief-text"]').setValue('abc')
    expect(w.get('[data-test="brief-text"]').attributes('maxlength')).toBe('20000')
    expect(w.get('[data-test="brief-save"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="brief-save"]').trigger('click'); await settle(3)
    expect(server.saved('brief').map((body) => body.text)).toEqual(['abc'])
    expect(ui.session().windows.brief.open).toBe(false)
    expect(documentPosts()).toEqual(['test-brief/revisions'])
    ui.session().openWindow('brief'); await settle(3)
    expect(w.get('[data-test="brief-text"]').element).toHaveProperty('value', 'abc')
    expect(server.saved('spec')).toHaveLength(0)
  })

  it('preserves its draft, shell position and minimized state across close and reopen', async () => {
    const w = await ui.render(['brief'])
    await w.get('[data-test="brief-text"]').setValue('Retained')
    await w.get('.ui-modeless-titlebar').trigger('mousedown', { clientX: 180, clientY: 150 })
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 230, clientY: 190 }))
    document.dispatchEvent(new MouseEvent('mouseup'))
    await w.get('button[data-modeless-action="minimize"]').trigger('click')
    expect(ui.session().windows.brief.minimized).toBe(true)
    ui.session().closeWindow('brief'); await settle(3)
    expect(ui.session().windows.brief.geometry.x).toBe(230)
    ui.session().openWindow('brief'); await settle(3)
    expect(ui.session().windows.brief.minimized).toBe(false)
    expect(w.get('[data-test="brief-text"]').element).toHaveProperty('value', 'Retained')
    expect(w.get('.ui-modeless-panel').attributes('style')).toContain('left: 230px')
  })
})

describe('a brief save is never reported as saved when it is refused or uncertain', () => {
  it('keeps a refused instruction draft open and never reports it saved', async () => {
    server.next('brief', httpError(409, { ok: false, error: { code: 'revision_conflict', params: {} } }))
    const w = await ui.render(['brief'])
    await w.get('[data-test="brief-text"]').setValue('keep my draft')
    await w.get('[data-test="brief-save"]').trigger('click'); await settle(3)
    expect(ui.session().windows.brief.open).toBe(true)
    expect(w.get('[data-test="brief-text"]').element).toHaveProperty('value', 'keep my draft')
    expect(w.find('[data-test="brief-conflict"]').exists()).toBe(true)
    expect(documentPosts()).toEqual(['test-brief/revisions'])
    expect(server.saved('brief')).toHaveLength(1)
  })

  it('a resent uncertain brief request is acknowledged as ITS text: the newer draft stays open, unsaved, and goes out with a new key next', async () => {
    server.next('brief', networkError())
    const w = await ui.render(['brief'])
    await w.get('[data-test="brief-text"]').setValue('A')
    await w.get('[data-test="brief-save"]').trigger('click'); await settle(3)
    expect(ui.session().windows.brief.open).toBe(true)
    await w.get('[data-test="brief-text"]').setValue('B')
    await w.get('[data-test="brief-save"]').trigger('click'); await settle(3)
    // the server stored the held request A, never B
    expect(server.saved('brief').at(-1)!.text).toBe('A')
    expect(ui.session().windows.brief.open).toBe(true)
    expect(w.get('[data-test="brief-text"]').element).toHaveProperty('value', 'B')
    expect(w.get('[data-test="brief-save"]').attributes('disabled')).toBeUndefined()
    // the next explicit save sends B on the confirmed N+1
    await w.get('[data-test="brief-save"]').trigger('click'); await settle(3)
    expect(server.saved('brief').at(-1)!.text).toBe('B')
  })
})

describe('the test card windows follow the existing window rules', () => {
  const heading = (w: VueWrapper) => w.get('.ui-modeless-title')
  it('the scenario window header names Scenario without the TS code; ids use the identifier type and ✎ is an icon button', async () => {
    const w = await ui.render(['scenario'])
    expect(heading(w).text()).toBe('시나리오')
    expect(heading(w).find('.mark').exists()).toBe(false)
    expect(w.get('[data-case="TC-1"] .case-id').text()).toBe('TC-1')
    expect(w.find('[data-case="TC-1"] .mono').exists()).toBe(false)
    const edit = w.findAll('[data-test="scenario-edit"]')[0]
    expect(edit.classes()).toContain('ui-icon-btn'); expect(edit.attributes('title')).toBe('TC-1 편집')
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

  it('the brief window is the requirement document editor: the title alone, the text filling it, [Cancel] · [Save] · [Close] in the bar', async () => {
    const w = await ui.render(['brief'])
    expect(heading(w).text()).toBe('지시서')
    expect(heading(w).find('.mark').exists()).toBe(false)
    const text = w.get('[data-test="brief-text"]')
    expect(text.element.tagName).toBe('TEXTAREA'); expect(text.classes()).toContain('brief-textarea')
    expect(text.attributes('aria-label')).toBe('추가 지시')
    expect(w.find('[data-test="brief-window"] label').exists()).toBe(false)
    const bar = w.get('.brief-bar')
    expect(bar.findAll('[data-test]').map((b) => b.attributes('data-test'))).toEqual(['brief-save', 'brief-close'])
    expect(bar.get('[data-test="brief-save"]').classes()).toContain('ui-btn--primary')
    expect(bar.get('[data-test="brief-close"]').classes()).toContain('ui-btn--secondary')
    expect(bar.text().replace(/\s+/g, '')).toBe('저장닫기')
    expect(w.find('[data-test="brief-reason"]').exists()).toBe(false)
  })

  it('has one close action and retains unsaved session text on reopen', async () => {
    const w = await ui.render(['brief'])
    await w.get('[data-test="brief-text"]').setValue('Changed')
    expect(w.find('[data-test="brief-cancel"]').exists()).toBe(false)
    await w.get('[data-test="brief-close"]').trigger('click'); await settle(3)
    expect(ui.session().windows.brief.open).toBe(false)
    ui.session().openWindow('brief'); await settle(3)
    expect(w.get('[data-test="brief-text"]').element).toHaveProperty('value', 'Changed')
    expect(server.saved('brief')).toHaveLength(0)
  })
})
