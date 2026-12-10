// The body diagnosis and recovery client contract, and the viewer's recover flow: a diagnosed method is sent back, a
// refusal is shown and the diagnosis is read again, and only guidance is shown for a method the viewer cannot run.
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import {
  bodyRecoveryBulk,
  bodyRecoveryChunks,
  bodyRecoveryDiagnose,
  bodyRecoveryFlowOf,
  bodyRecoveryRecover,
  bodyRecoveryRefusalOf,
  toBodyRecoveryDiagnosis,
} from '@/features/document'
import MdViewer from '@/features/documentWindow/MdViewer.vue'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { exposed } from '@testkit/mount/exposed'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import type { VueWrapper } from '@vue/test-utils'

const FLOW = 'test2.default.0052'
const DOC = `${FLOW}.0002-N`
const DIAGNOSIS = 'GET /api/v1/documents/body-diagnosis'
const CONTENT = 'GET /api/v1/documents/content'
const REGENERATE = 'POST /api/v1/documents/:doc/regenerate'
const BULK = 'POST /api/v1/documents/body-recovery'

// A failed request as the callers below read it: its status and body.
const failure = (status: number, data: object) => ({ isAxiosError: true, response: { status, data } })

const item = (over: Record<string, unknown> = {}) => ({
  doc_id: DOC,
  code: '0002-N',
  title: '조사 · 지시서',
  type: 'N',
  status: 'draft',
  file_path: 'documents/test2/main/default/0052/0002-N_instruction.md',
  reason: 'file_not_found',
  method: 'regenerate_card_draft',
  recoverable: true,
  body_loss: 'possible',
  origin: { card: true, node_key: 'n_req', slot: 'instruction', unsubmitted: true, untouched_proven: false, inherited_body: false },
  candidate: null,
  evidence: null,
  ...over,
})

const diagnosis = (items: object[]) => ({
  ok: true,
  scope: { kind: 'group', id: FLOW, project_id: 'test2' },
  storage_root: {
    effective: 'D:/flowgate/storage',
    source: 'project_setting',
    configured: { env: null, project: 'D:/flowgate/storage', system: 'D:/flowgate/storage_old', default: 'C:/s' },
  },
  summary: { checked: 7, unreadable: items.length, recoverable: items.length, storage_root_suspect: 0, suspect_roots: [] },
  items,
  fingerprint: 'f'.repeat(64),
})

interface ViewerExposed {
  status: { state: string; recoverable: boolean; recovering: boolean }
  recover: () => Promise<void>
}

const el = (wrapper: VueWrapper, id: string) => wrapper.find(`[data-test="${id}"]`)

describe('the diagnosis read sends its scope and keeps its items', () => {
  it('reads a diagnosis with its scope, root, summary and items', async () => {
    const read = apiFake.on(
      DIAGNOSIS,
      apiFake.ok(diagnosis([
        item(),
        item({
          doc_id: `${FLOW}.0015-D`,
          method: 'fix_storage_root',
          recoverable: false,
          body_loss: null,
          origin: { card: false },
          evidence: { root: 'D:/old', source: 'system_setting' },
        }),
      ])),
    )
    const result = await bodyRecoveryDiagnose({ groupId: FLOW })
    expect(read.requests[0]!.query).toEqual({ group_id: FLOW })
    expect(result.scope).toEqual({ kind: 'group', id: FLOW, projectId: 'test2' })
    expect(result.storageRoot.configured.system).toBe('D:/flowgate/storage_old')
    expect(result.items.map((i) => [i.method, i.recoverable, i.bodyLoss, i.card, i.evidenceRoot])).toEqual([
      ['regenerate_card_draft', true, 'possible', true, null],
      ['fix_storage_root', false, null, false, 'D:/old'],
    ])
    await bodyRecoveryDiagnose({ projectId: 'test2' })
    expect(read.requests[1]!.query).toEqual({ project_id: 'test2' })
    expect(toBodyRecoveryDiagnosis(null).items).toEqual([])
  })
})

describe('a recovery sends the diagnosed method and reads the loss', () => {
  it('sends the diagnosed method and reads the loss', async () => {
    const regenerate = apiFake.on(REGENERATE, apiFake.ok({ method: 'regenerate_card_draft', body_loss: 'possible', body_lost: true }))
    expect(await bodyRecoveryRecover(DOC, 'regenerate_card_draft')).toEqual({
      docId: DOC,
      status: 'recovered',
      method: 'regenerate_card_draft',
      bodyLoss: 'possible',
      refusal: null,
    })
    expect(regenerate.requests[0]!.path).toBe(`/api/v1/documents/${encodeURIComponent(DOC)}/regenerate`)
    expect(regenerate.requests[0]!.body).toEqual({ expected_method: 'regenerate_card_draft' })
  })

  it.each([
    [failure(404, { detail: 'Document not found: x' }), 'not_found'],
    [failure(409, { detail: '…', error: 'diagnosis_changed', diagnosis: {} }), 'diagnosis_changed'],
    [failure(409, { detail: '…', error: 'target_in_use', evidence: {} }), 'target_in_use'],
    [failure(409, { detail: 'TR2 recovery requires its canonical JSON document.' }), 'tr2_not_supported'],
    [failure(409, { detail: 'Modification not allowed: the group has been disposed.' }), 'group_disposed'],
    [failure(423, { error: { code: 'GROUP_AI_RUN_LOCKED' } }), 'group_ai_running'],
    [failure(500, {}), null],
  ])('maps a single refusal to its code (%#)', (error, code) => {
    expect(bodyRecoveryRefusalOf(error)).toBe(code)
  })
})

describe('bulk recovery sends at most fifty selections per request', () => {
  it('sends more than 50 selections in chunks and never counts a refusal as recovered', async () => {
    const selections = Array.from({ length: 51 }, (_, i) => ({
      docId: `${FLOW}.${String(i + 1).padStart(4, '0')}-D`,
      expectedMethod: 'regenerate_stub' as const,
    }))
    expect(bodyRecoveryChunks(selections).map((c) => c.length)).toEqual([50, 1])
    const bulk = apiFake.on(BULK, (request) => {
      const body = request.body as { selections: { doc_id: string }[] }
      return apiFake.ok({
        ok: true,
        results: body.selections.map((s, i) => ({
          doc_id: s.doc_id,
          status: i === 0 ? 'refused' : 'recovered',
          method: i === 0 ? null : 'regenerate_stub',
          body_loss: i === 0 ? null : 'lost',
          refusal: i === 0 ? { error: 'target_in_use', detail: '…', evidence: {} } : null,
        })),
      })
    })
    const out = await bodyRecoveryBulk(selections)
    expect(bulk.requests).toHaveLength(2)
    expect(bulk.requests[0]!.path).toBe('/api/v1/documents/body-recovery')
    expect((bulk.requests[0]!.body as { selections: unknown[] }).selections).toHaveLength(50)
    expect((bulk.requests[1]!.body as { selections: unknown[] }).selections).toEqual([
      { doc_id: selections[50]!.docId, expected_method: 'regenerate_stub' },
    ])
    expect([out.recovered, out.refused, out.failed]).toEqual([49, 2, 0])
    expect(out.results.map((r) => r.docId)).toEqual(selections.map((s) => s.docId))
    expect(out.results[0]!.refusal).toBe('target_in_use')
  })
})

describe('the document id names its Flow, and every recovery string is translated', () => {
  it("finds a document's Flow from its id", () => {
    expect(bodyRecoveryFlowOf(DOC)).toBe(FLOW)
    expect(bodyRecoveryFlowOf('nodot')).toBeNull()
  })

  it('has every recovery string in ko, en and ja', () => {
    const keys = (tree: Record<string, unknown>, prefix = ''): string[] =>
      Object.entries(tree).flatMap(([key, value]) =>
        value && typeof value === 'object' ? keys(value as Record<string, unknown>, `${prefix}${key}.`) : [`${prefix}${key}`],
      )
    const recover = (messages: { document: { recover: Record<string, unknown> } }) => keys(messages.document.recover).sort()
    expect(recover(en)).toEqual(recover(ko))
    expect(recover(ja)).toEqual(recover(ko))
    for (const code of [
      'not_found',
      'file_exists',
      'read_error',
      'diagnosis_changed',
      'storage_root_mismatch',
      'group_disposed',
      'group_ai_running',
      'target_in_use',
      'tr2_not_supported',
      'internal_error',
    ]) {
      expect(recover(ko)).toContain(`refusal.${code}`)
    }
  })
})

describe('the viewer recovers an unreadable body', () => {
  // The body read answers 404 with a reason, so the viewer reads the diagnosis of the body's Flow.
  function unreadable(items: object[]) {
    const diagnose = apiFake.on(DIAGNOSIS, apiFake.ok(diagnosis(items)))
    return diagnose
  }

  it('recovers with the diagnosed method, reloads and says the body may be lost', async () => {
    const diagnose = unreadable([item()])
    apiFake.on(
      CONTENT,
      httpError(404, { detail: 'Not found', reason: 'file_not_found' }),
      apiFake.ok({ content: '---\ntitle: 조사 · 지시서\n---\n' }),
    )
    const regenerate = apiFake.on(REGENERATE, apiFake.ok({ method: 'regenerate_card_draft', body_loss: 'possible', body_lost: true }))
    const { wrapper } = await mountApp(MdViewer, { props: { docId: DOC, canReenter: true } })
    const w = wrapper as unknown as VueWrapper
    await waitUntil(() => expect(exposed<ViewerExposed>(w).status).toEqual({ state: 'unreadable', recoverable: true, recovering: false }))
    expect(diagnose.requests[0]!.query).toEqual({ group_id: FLOW })
    expect(regenerate.requests).toHaveLength(0)
    await exposed<ViewerExposed>(w).recover()
    await waitUntil(() => expect(el(w, 'md-viewer-unreadable').exists()).toBe(false))
    expect(regenerate.requests[0]!.body).toEqual({ expected_method: 'regenerate_card_draft' })
    expect(el(w, 'md-viewer-recover-notice').text()).toBe(i18n.global.t('gui.document.recover.loss.possible'))
  })

  it.each([
    ['fix_storage_root', 'gui.document.recover.guide.fix_storage_root'],
    ['read_error_manual', 'gui.document.recover.guide.read_error_manual'],
  ])('shows only guidance for %s', async (method, key) => {
    unreadable([item({ method, recoverable: false, body_loss: null })])
    apiFake.on(CONTENT, httpError(404, { detail: 'Not found', reason: 'file_not_found' }))
    const { wrapper } = await mountApp(MdViewer, { props: { docId: DOC, canReenter: true } })
    const w = wrapper as unknown as VueWrapper
    await waitUntil(() => expect(el(w, 'md-viewer-recover-guide').exists()).toBe(true))
    expect(exposed<ViewerExposed>(w).status).toEqual({ state: 'unreadable', recoverable: false, recovering: false })
    expect(el(w, 'md-viewer-recover-guide').text()).toBe(i18n.global.t(key))
  })

  it('shows a refusal and diagnoses again', async () => {
    const diagnose = unreadable([item()])
    apiFake.on(CONTENT, httpError(404, { detail: 'Not found', reason: 'file_not_found' }))
    apiFake.on(
      REGENERATE,
      httpError(409, { detail: '…', error: 'diagnosis_changed', diagnosis: {} }),
    )
    const { wrapper } = await mountApp(MdViewer, { props: { docId: DOC, canReenter: true } })
    const w = wrapper as unknown as VueWrapper
    await waitUntil(() => expect(exposed<ViewerExposed>(w).status.recoverable).toBe(true))
    await exposed<ViewerExposed>(w).recover()
    await waitUntil(() => expect(el(w, 'md-viewer-recover-notice').text()).toBe(i18n.global.t('gui.document.recover.refusal.diagnosis_changed')))
    await settle(2)
    expect(diagnose.requests).toHaveLength(2)
    expect(el(w, 'md-viewer-unreadable').exists()).toBe(true)
  })

  it('offers nothing and reads no diagnosis without permission', async () => {
    const diagnose = unreadable([item()])
    apiFake.on(CONTENT, httpError(404, { detail: 'Not found', reason: 'file_not_found' }))
    const { wrapper } = await mountApp(MdViewer, { props: { docId: DOC, canReenter: false } })
    const w = wrapper as unknown as VueWrapper
    await settle(3)
    expect(exposed<ViewerExposed>(w).status.recoverable).toBe(false)
    expect(diagnose.requests).toHaveLength(0)
  })
})
