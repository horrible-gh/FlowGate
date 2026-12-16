// The AI call window of a document, mounted by DocumentWindows:
// - opening reads the project's AIs (the default first) and the group's live run; the AI is called only by [실행];
// - [실행] sends action_scope edit, mode single, the pinned AI and the opinion as `messages`, never a review loop;
// - the run is followed every poll period until it ends; the window and the line say the AI works, the opener hears the end;
// - a live run of the group started elsewhere is followed the same way until it ends (or is gone);
// - 409 run_in_progress shows the server's message as it is; the other refusals show the code's words with it.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import {
  DOCUMENT_AI_POLL_MS,
  DocumentWindows,
  closeAllDocumentWindows,
  documentAiRunOf,
  documentAiRunning,
  documentAiWindowList,
  openDocumentAiWindow,
} from '@/features/documentWindow'
import { documentAiFailure, documentAiMessages, documentAiPhase, documentAiRunnable } from '@/features/documentWindow/documentAiModel'
import taskMessages from '@/features/designer/inspector/features/taskCard/messages'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const FLOW = 'flowgate.v02.0056'
const DOC = `${FLOW}.0021-TR`
const PROVIDERS = 'GET /api/v1/ai-invoke/providers'
const ACTIVE = 'GET /api/v1/ai-invoke/active'
const RUN_1 = 'GET /api/v1/ai-invoke/run_1'
const RUN_X = 'GET /api/v1/ai-invoke/run_x'
const START = 'POST /api/v1/ai-invoke/start'

// The live state the server answers with; each test sets what it needs before the window is opened.
let runStatus: Record<string, unknown> = {}
let otherStatus: Record<string, unknown> | 'gone' = {}
let active: Record<string, unknown> = { active: false }
let clock: FakeClock

beforeEach(async () => {
  closeAllDocumentWindows()
  clock = fakeClock()
  runStatus = { status: 'running' }
  otherStatus = { status: 'running' }
  active = { active: false }
  apiFake.on(PROVIDERS, apiFake.ok({ providers: [{ id: 'aip_sonnet', name: 'Sonnet' }, { id: 'aip_opus', name: 'Opus' }], default_provider_id: 'aip_opus' }))
  apiFake.on(ACTIVE, () => apiFake.ok(active))
  apiFake.on(RUN_1, () => apiFake.ok(runStatus))
  apiFake.on(RUN_X, (): Reply => (otherStatus === 'gone' ? httpError(404, { code: 'run_not_found' }) : apiFake.ok(otherStatus)))
  await mountApp(DocumentWindows, {})
})

afterEach(() => {
  closeAllDocumentWindows()
})

const q = (id: string) => document.body.querySelector<HTMLElement>(`[data-test="${id}"]`)
const text = (node: Element | null | undefined) => node?.textContent?.replace(/\s+/g, ' ').trim() ?? null

async function click(node: HTMLElement | null): Promise<void> {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle(3)
}

async function open(finished?: () => void): Promise<void> {
  openDocumentAiWindow({ docId: DOC, groupId: FLOW, projectId: 'flowgate', name: '레포트', title: '작업레포트', finished })
  await settle(3)
}

describe('the AI call window rules (documentAiModel)', () => {
  it('phase, [Run] and the opinion sent', () => {
    expect(documentAiPhase(true, null)).toBe('starting')
    expect(documentAiPhase(false, null)).toBe('idle')
    expect(documentAiPhase(false, { finished: false })).toBe('running')
    expect(documentAiPhase(false, { finished: true })).toBe('finished')
    expect(documentAiRunnable('aip', 'idle')).toBe(true)
    expect(documentAiRunnable('aip', 'finished')).toBe(true)
    expect(documentAiRunnable('aip', 'running')).toBe(false)
    expect(documentAiRunnable('', 'idle')).toBe(false)
    expect(documentAiMessages('  ')).toEqual([])
    expect(documentAiMessages('고쳐 주세요')).toEqual(['고쳐 주세요'])
  })

  it('a refusal: run_in_progress is the server message as it is; others show the code words with it', () => {
    expect(documentAiFailure({ code: 'run_in_progress', status: 409, network: false, message: '다른 실행 중' }))
      .toEqual({ key: 'run_in_progress', message: '다른 실행 중', verbatim: true })
    expect(documentAiFailure({ code: 'run_in_progress', status: 409, network: false, message: '' }))
      .toEqual({ key: 'run_in_progress', message: '', verbatim: false })
    expect(documentAiFailure({ code: 'validation_failed', status: 422, network: false, message: 'bad' }))
      .toEqual({ key: 'invalid', message: 'bad', verbatim: false })
    expect(documentAiFailure({ code: 'permission_denied', status: 403, network: false, message: '' })).toMatchObject({ key: 'forbidden' })
    expect(documentAiFailure({ code: null, status: null, network: true, message: '' })).toMatchObject({ key: 'network' })
  })
})

describe('the AI call window', () => {
  it('opening reads the AIs and the live run only; the project default is picked; one window per document', async () => {
    await open()
    await open()
    expect(documentAiWindowList()).toHaveLength(1)
    expect(text(q('document-ai-heading'))).toContain('AI 호출')
    expect(text(q('document-ai-doc'))).toBe('레포트 · 작업레포트')
    expect((q('document-ai-provider') as HTMLSelectElement).value).toBe('aip_opus')
    expect(apiFake.requests.find((r) => r.path === '/api/v1/ai-invoke/providers')!.query).toEqual({ project: 'flowgate' })
    expect(apiFake.requests.find((r) => r.path === '/api/v1/ai-invoke/active')!.query).toEqual({ group_id: FLOW })
    expect(apiFake.requests.filter((r) => r.method === 'POST')).toEqual([])
    expect(q('document-ai-hint')).toBeNull()
  })

  it('[Run]: edit, single, the pinned AI and the opinion, no review loop; followed until it ends', async () => {
    const finished = vi.fn()
    const start = apiFake.on(START, apiFake.ok({ run_id: 'run_1', status: 'running' }))
    await open(finished)
    const opinion = q('document-ai-opinion') as HTMLTextAreaElement
    opinion.value = '테스트 절을 보강해 주세요'
    opinion.dispatchEvent(new Event('input', { bubbles: true }))
    await settle(2)
    await click(q('document-ai-run'))
    expect(start.requests).toHaveLength(1)
    expect(start.requests[0]!.body).toEqual({
      project: 'flowgate',
      module: 'v02',
      group: '0056',
      doc_ref: DOC,
      action_scope: 'edit',
      mode: 'single',
      provider_id: 'aip_opus',
      provider_pinned: true,
      messages: ['테스트 절을 보강해 주세요'],
    })
    expect(start.requests[0]!.body).not.toHaveProperty('document_review_loop')
    expect(q('document-ai-window')!.getAttribute('data-phase')).toBe('running')
    expect(text(q('document-ai-status'))).toBe('AI 작업 중 (run_1)')
    expect(documentAiRunning(DOC)).toBe(true)
    expect((q('document-ai-run') as HTMLButtonElement).disabled).toBe(true)

    // Still running at the first read.
    await clock.advance(DOCUMENT_AI_POLL_MS)
    await settle(2)
    expect(apiFake.requests.filter((r) => r.path === '/api/v1/ai-invoke/run_1')).toHaveLength(1)
    expect(documentAiRunning(DOC)).toBe(true)
    expect(finished).not.toHaveBeenCalled()

    runStatus = { status: 'finished', end_reason: 'completed' }
    await clock.advance(DOCUMENT_AI_POLL_MS)
    await waitUntil(() => expect(finished).toHaveBeenCalledTimes(1))
    expect(documentAiRunOf(DOC)).toMatchObject({ runId: 'run_1', finished: true, endReason: 'completed' })
    expect(documentAiRunning(DOC)).toBe(false)
    expect(text(q('document-ai-status'))).toBe('AI 실행이 끝났습니다 (completed)')
    expect((q('document-ai-run') as HTMLButtonElement).disabled).toBe(false)
  })

  it('the group live run on this document marks the line as working', async () => {
    active = { active: true, run_id: 'run_x', status: 'running', doc_ref: DOC }
    await open()
    expect(documentAiRunning(DOC)).toBe(true)
    expect(text(q('document-ai-busy'))).toBe('이 문서에서 다른 AI 실행이 진행 중입니다.')
  })

  it('a live run started elsewhere is followed until it ends: the line and the note let go of it', async () => {
    const finished = vi.fn()
    active = { active: true, run_id: 'run_x', status: 'running', doc_ref: DOC }
    await open(finished)
    expect(documentAiRunning(DOC)).toBe(true)
    expect(text(q('document-ai-busy'))).toBe('이 문서에서 다른 AI 실행이 진행 중입니다.')
    const requestsTo = (path: string) => apiFake.requests.filter((r) => r.path === path).length
    expect(requestsTo('/api/v1/ai-invoke/active')).toBe(1)

    // Still running at the first read: nothing changes.
    await clock.advance(DOCUMENT_AI_POLL_MS)
    await settle(2)
    expect(requestsTo('/api/v1/ai-invoke/run_x')).toBe(1)
    expect(documentAiRunning(DOC)).toBe(true)

    // It ends in the other tab: the next read lets go of it and reads the group again.
    otherStatus = { status: 'finished', end_reason: 'completed' }
    active = { active: false }
    await clock.advance(DOCUMENT_AI_POLL_MS)
    await waitUntil(() => expect(finished).toHaveBeenCalledTimes(1))
    expect(requestsTo('/api/v1/ai-invoke/run_x')).toBe(2)
    expect(requestsTo('/api/v1/ai-invoke/active')).toBe(2)
    expect(documentAiRunning(DOC)).toBe(false)
    expect(q('document-ai-busy')).toBeNull()
    expect(documentAiRunOf(DOC)).toBeUndefined()
    expect((q('document-ai-run') as HTMLButtonElement).disabled).toBe(false)

    // Nothing is followed any more.
    await clock.advance(DOCUMENT_AI_POLL_MS * 3)
    await settle(2)
    expect(requestsTo('/api/v1/ai-invoke/run_x')).toBe(2)
  })

  it('a live run started elsewhere that is gone (404) is let go too, even before the group read catches up', async () => {
    const otherDoc = `${FLOW}.0099-TR`
    active = { active: true, run_id: 'run_x', status: 'running', doc_ref: otherDoc }
    await open()
    expect(documentAiRunning(otherDoc)).toBe(true)
    expect(text(q('document-ai-busy'))).toBe('이 플로우에서 다른 AI 실행이 진행 중입니다.')
    otherStatus = 'gone'
    // The group read failing afterwards keeps what the run read said.
    apiFake.on(ACTIVE, httpError(500, {}))
    await clock.advance(DOCUMENT_AI_POLL_MS)
    await waitUntil(() => expect(documentAiRunning(otherDoc)).toBe(false))
    expect(q('document-ai-busy')).toBeNull()
  })

  it('409 run_in_progress: the server message as it is; nothing is followed', async () => {
    await open()
    apiFake.on(START, httpError(409, { code: 'run_in_progress', message: '이 그룹에서 다른 AI 실행이 진행 중입니다 (run_9)', run_id: 'run_9' }))
    await click(q('document-ai-run'))
    expect(text(q('document-ai-failure'))).toBe('이 그룹에서 다른 AI 실행이 진행 중입니다 (run_9)')
    expect(q('document-ai-failure')!.getAttribute('data-key')).toBe('run_in_progress')
    expect(documentAiRunOf(DOC)).toBeUndefined()
    expect(documentAiRunning(DOC)).toBe(false)
  })

  it('another refusal: the code words with the server message', async () => {
    await open()
    apiFake.on(START, httpError(403, { code: 'permission_denied', message: '권한 없음' }))
    await click(q('document-ai-run'))
    expect(text(q('document-ai-failure'))).toBe('AI를 실행할 권한이 없습니다. — 권한 없음')
  })
})

// The AI window's kind follows the language from the line's nameKey; the document title, the AI choices and the opinion
// stay as they are. Without a key, or with one the catalog does not have, the name is shown as it came.
describe('the kind name of the AI call window', () => {
  const KEY = 'gui.inspector.taskCard.slot.report'
  for (const locale of ['ko', 'en', 'ja'] as const) {
    i18n.global.mergeLocaleMessage(locale, { gui: { inspector: { taskCard: taskMessages[locale] } } })
  }

  it('changes only the kind on a language switch, keeping the title, the opinion and the window', async () => {
    openDocumentAiWindow({ docId: DOC, groupId: FLOW, projectId: 'flowgate', name: '레포트', nameKey: KEY, title: '작업레포트 원제목' })
    await settle(3)
    expect(text(q('document-ai-doc'))).toBe('레포트 · 작업레포트 원제목')
    expect(q('document-ai-doc')?.getAttribute('title')).toBe('레포트 · 작업레포트 원제목')
    const opinion = document.body.querySelector<HTMLTextAreaElement>('textarea')
    if (opinion) {
      opinion.value = '의견 원문'
      opinion.dispatchEvent(new Event('input'))
    }
    i18n.global.locale.value = 'ja'
    await settle(3)
    expect(text(q('document-ai-doc'))).toBe('レポート · 작업레포트 원제목')
    expect(q('document-ai-doc')?.getAttribute('title')).toBe('レポート · 작업레포트 원제목')
    if (opinion) expect(opinion.value).toBe('의견 원문')
    openDocumentAiWindow({ docId: DOC, groupId: FLOW, projectId: 'flowgate', name: '레포트', nameKey: KEY, title: '작업레포트 원제목' })
    await settle(3)
    expect(documentAiWindowList()).toHaveLength(1)
    expect(apiFake.requests.filter((r) => r.method === 'POST')).toEqual([])
  })

  it.each([
    ['no nameKey', {}],
    ['an unknown nameKey', { nameKey: 'gui.inspector.taskCard.slot.nope' }],
  ])('shows name as it came for %s', async (_label, extra) => {
    i18n.global.locale.value = 'en'
    openDocumentAiWindow({ docId: DOC, groupId: FLOW, projectId: 'flowgate', name: '레포트', title: '작업레포트', ...extra })
    await settle(3)
    expect(text(q('document-ai-doc'))).toBe('레포트 · 작업레포트')
  })
})

it('notifies the opener before submitting, and reports a start that fails at the server', async () => {
  const submitting = vi.fn(() => false)
  const rejected = vi.fn()
  openDocumentAiWindow({ docId: DOC, groupId: FLOW, projectId: 'flowgate', name: 'Scenario', title: '', submitting, rejected })
  await settle(3)
  const start = apiFake.on(START, (): Reply => {
    expect(submitting).toHaveBeenCalledTimes(2)
    return httpError(403, {})
  })
  await click(q('document-ai-run'))
  expect(submitting).toHaveBeenCalledTimes(1)
  expect(start.requests).toHaveLength(0)
  submitting.mockReturnValue(true)
  await click(q('document-ai-run'))
  expect(start.requests).toHaveLength(1)
  expect(rejected).toHaveBeenCalledTimes(1)
})
