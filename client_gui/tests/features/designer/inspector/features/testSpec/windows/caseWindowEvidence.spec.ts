// The case window's evidence: one fixed row per kind, the kind's modeless evidence window (search, delete, add), and the side
// windows that stay beside the case window and never over it.
import { describe, expect, it } from 'vitest'
import { ref, defineComponent, h } from 'vue'
import TestEvidenceRows from '@/features/documentWindow/TestEvidenceRows.vue'
import TestEvidenceWindow from '@/features/documentWindow/TestEvidenceWindow.vue'
import { useTestEvidence, type TestEvidence } from '@/features/documentWindow/testEvidenceModel'
import { besideSpot } from '@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { getRetryDelayMs } from '@shared/api'
import { fakeClock } from '@testkit/time/fakeClock'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'

type Kind = 'input' | 'log' | 'output'
const EVIDENCE = '/api/v1/documents/ts/test-spec/evidence'
const CASE_EVIDENCE = '/api/v1/documents/ts/test-spec/cases/TC-1/evidence'
const ATTACHMENTS = '/api/v1/flows/flow-1/attachments'

const file = (key: string, kind: Kind, attempt = 1) => ({ key, filename: `${key}.txt`, download_url: `/d/${key}`, preview_url: `/p/${key}`, test_evidence: { kind, attempt } })
let stored: ReturnType<typeof file>[] = []
const many = (kind: Kind, n: number) => Array.from({ length: n }, (_, i) => file(`${kind}-${String(i + 1).padStart(3, '0')}`, kind))
/** The listing answer for the case `TC-1` at `attempt`, read from the stored files. */
const listingBody = (attempt = 1) => ({ attachments: stored, cases: { 'TC-1': { attempt, pass_reason: null } } })

/** The evidence routes of the case window, answered from `stored`; a delete takes the file out of it. */
function serveEvidence(attempt = 1) {
  apiFake.on(`GET ${EVIDENCE}`, () => apiFake.ok(listingBody(attempt)))
  apiFake.on('GET /api/v1/documents/:doc/test-spec/evidence/:key/preview', apiFake.ok({ kind: 'text', text: 'head' }))
  apiFake.on(`GET ${ATTACHMENTS}`, () => apiFake.ok({ attachments: stored.map((f) => ({ key: f.key, content_sha256: `sha-${f.key}` })) }))
  apiFake.on(`DELETE ${ATTACHMENTS}/:key`, (request: RecordedRequest) => {
    const key = decodeURIComponent(request.path.split('/attachments/')[1]!.split('?')[0]!)
    stored = stored.filter((f) => f.key !== key)
    return apiFake.ok({ deleted: true })
  })
  return apiFake.on(`POST ${CASE_EVIDENCE}`, apiFake.ok({}))
}

async function harness(open: Kind[] = [], caseId = ref('TC-1')) {
  const eligibility: (string | null)[] = []
  let changed = 0
  let model!: TestEvidence
  const Host = defineComponent({
    setup() {
      model = useTestEvidence(() => ({ tsId: 'ts', caseId: caseId.value, flowId: 'flow-1', revision: 1 }), {
        eligibility: (value) => { eligibility.push(value) }, changed: () => { changed++ },
      })
      const kinds = ref<Kind[]>(open)
      return () => h('div', [
        h(TestEvidenceRows, { evidence: model, open: kinds.value, onToggle: (kind: Kind) => { kinds.value = kinds.value.includes(kind) ? kinds.value.filter((k) => k !== kind) : [...kinds.value, kind] } }),
        ...kinds.value.map((kind) => h(TestEvidenceWindow, { key: kind, evidence: model, kind, caseId: 'TC-1', x: 0, y: 0 })),
      ])
    },
  })
  const { wrapper } = await mountApp(Host, { stubs: { teleport: true } })
  return { wrapper, eligibility, changed: () => changed, model: () => model }
}

describe('case window evidence rows', () => {
  it('shows name · count · the two newest files · [all N] · add, and only name + add for an empty kind', async () => {
    stored = [...many('input', 3), file('out-1', 'output')]
    serveEvidence()
    const { wrapper, eligibility } = await harness()
    await settle(3)
    const input = wrapper.get('[data-test="case-evidence-input"]')
    expect(input.get('[data-test="case-evidence-count-input"]').text()).toBe('3')
    expect(input.findAll('[data-test="case-evidence-recent"]').map((c: { text: () => string }) => c.text())).toEqual(['input-003.txt', 'input-002.txt'])
    expect(input.get('[data-test="case-evidence-all-input"]').text()).toContain('전체 3')
    const log = wrapper.get('[data-test="case-evidence-log"]')
    expect(log.find('[data-test="case-evidence-count-log"]').exists()).toBe(false)
    expect(log.find('[data-test="case-evidence-all-log"]').exists()).toBe(false)
    expect(log.findAll('[data-test="case-evidence-recent"]')).toHaveLength(0)
    expect(log.text()).toBe('로그＋ 추가')
    expect(log.text()).not.toContain('없음')
    expect(eligibility.at(-1)).toBeNull()
    wrapper.unmount()
  })

  it('keeps the same rows for 20 or 200 files per kind (only two names drawn, no list in the case window)', async () => {
    serveEvidence()
    const shape = async (n: number) => {
      stored = [...many('input', n), ...many('log', n), ...many('output', n)]
      const { wrapper } = await harness()
      await settle(3)
      const out = (['input', 'log', 'output'] as const).map((kind) => ({
        chips: wrapper.get(`[data-test="case-evidence-${kind}"]`).findAll('[data-test="case-evidence-recent"]').length,
        count: wrapper.get(`[data-test="case-evidence-count-${kind}"]`).text(),
      }))
      const nodes = wrapper.get('[data-test="case-evidence"]').findAll('*').length
      wrapper.unmount()
      return { out, nodes }
    }
    const twenty = await shape(20), twoHundred = await shape(200)
    expect(twenty.out.map((o) => o.chips)).toEqual([2, 2, 2]); expect(twoHundred.out.map((o) => o.chips)).toEqual([2, 2, 2])
    expect(twenty.out.map((o) => o.count)).toEqual(['20', '20', '20']); expect(twoHundred.out.map((o) => o.count)).toEqual(['200', '200', '200'])
    expect(twoHundred.nodes).toBe(twenty.nodes)
    // Previews are read only for an open evidence window's kind, never for the rows.
    const previews = apiFake.requests.filter((request) => request.path.endsWith('/preview'))
    expect(previews).toHaveLength(0)
  })

  it('opens the kind window from [all N]: search, then delete one — the row count drops', async () => {
    stored = many('output', 12)
    serveEvidence()
    const { wrapper, changed } = await harness()
    await settle(3)
    await wrapper.get('[data-test="case-evidence-all-output"]').trigger('click'); await settle(3)
    const all = wrapper.get('[data-test="case-evidence-all-output"]')
    expect(all.classes()).toContain('all--open')
    expect(wrapper.findAll('[data-test="case-evidence-file"]')).toHaveLength(12)
    await wrapper.get('[data-test="case-evidence-search"]').setValue('output-01')
    const hits = wrapper.findAll('[data-test="case-evidence-file"]')
    expect(hits.map((f: { attributes: (n: string) => string | undefined }) => f.attributes('data-key'))).toEqual(['output-012', 'output-011', 'output-010'])
    await hits[1].get('[data-test="case-evidence-delete"]').trigger('click'); await settle(3)
    expect(apiFake.requests.some((request) => request.method === 'DELETE' && request.path === `${ATTACHMENTS}/output-011`)).toBe(true)
    expect(wrapper.get('[data-test="case-evidence-count-output"]').text()).toBe('11')
    expect(wrapper.findAll('[data-test="case-evidence-file"]').map((f: { attributes: (n: string) => string | undefined }) => f.attributes('data-key'))).toEqual(['output-012', 'output-010'])
    expect(changed()).toBe(1)
    wrapper.unmount()
  })

  it('adds from the window with the server attempt and kind, as the old evidence box did', async () => {
    stored = [file('log-1', 'log')]
    const upload = serveEvidence()
    const { wrapper, changed } = await harness(['log'])
    await settle(3)
    const panel = wrapper.findAll('.evidence-window')[0]
    await panel.trigger('drop', { dataTransfer: { files: [new File(['a'], 'a.log')] } })
    await waitUntil(() => changed() === 1)
    expect(upload.requests).toHaveLength(1)
    expect(upload.requests[0]!.path).toBe(CASE_EVIDENCE)
    expect(upload.requests[0]!.body).toMatchObject({ kind: 'log', attempt: '1' })
    wrapper.unmount()
  })

  it('empties the rows while another case is read: no [all N] of the previous case, no stale key with the new case', async () => {
    stored = many('output', 5)
    serveEvidence()
    const caseId = ref('TC-1')
    const { wrapper, model } = await harness([], caseId)
    await settle(3)
    expect(wrapper.get('[data-test="case-evidence-count-output"]').text()).toBe('5')
    const old = model().files.value[0]!
    const gate = apiFake.hold()
    apiFake.on(`GET ${EVIDENCE}`, gate.reply)
    caseId.value = 'TC-2'; await settle(2)
    // The new list is still being read: nothing of TC-1 is left to open, download or delete.
    expect(wrapper.find('[data-test="case-evidence-count-output"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="case-evidence-all-output"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="case-evidence-recent"]')).toHaveLength(0)
    // A TC-1 file kept by a caller is never fetched or deleted against TC-2.
    await model().download(old); await model().remove(old)
    expect(apiFake.requests.some((request) => request.path.includes('/attachments/') && request.method === 'DELETE')).toBe(false)
    gate.release(apiFake.ok({ attachments: [file('other-1', 'output')], cases: { 'TC-2': { attempt: 1, pass_reason: null } } }))
    await settle(3)
    expect(wrapper.get('[data-test="case-evidence-count-output"]').text()).toBe('1')
    expect(wrapper.findAll('[data-test="case-evidence-recent"]').map((c: { text: () => string }) => c.text())).toEqual(['other-1.txt'])
    wrapper.unmount()
  })

  it('keeps the same case list on screen while it is read again after a delete (add and delete off meanwhile)', async () => {
    stored = many('log', 3)
    serveEvidence()
    const { wrapper, model } = await harness(['log'])
    await settle(3)
    const gate = apiFake.hold()
    apiFake.on(`GET ${EVIDENCE}`, gate.reply)
    void model().refresh(); await settle(2)
    expect(wrapper.get('[data-test="case-evidence-count-log"]').text()).toBe('3')
    expect(wrapper.findAll('[data-test="case-evidence-delete"]').every((b: { attributes: (n: string) => string | undefined }) => b.attributes('disabled') !== undefined)).toBe(true)
    gate.release(apiFake.ok(listingBody()))
    await settle(3)
    wrapper.unmount()
  })

  it('folds the earlier attempts files under the previous-attempts summary, closed at first, as the old evidence box did', async () => {
    stored = [file('out-a1', 'output', 1), file('out-b1', 'output', 1), file('out-c2', 'output', 2)]
    serveEvidence(2)
    const { wrapper } = await harness(['output'])
    await settle(3)
    const previous = wrapper.get('[data-test="case-evidence-previous"]')
    expect((previous.element as HTMLDetailsElement).open).toBe(false)
    expect(previous.get('[data-test="case-evidence-previous-summary"]').text()).toBe('이전 시도 (2)')
    expect(previous.findAll('[data-test="case-evidence-file"]').map((f: { attributes: (n: string) => string | undefined }) => f.attributes('data-key'))).toEqual(['out-b1', 'out-a1'])
    const thisAttempt = () => wrapper.findAll('[data-test="case-evidence-list"] > ul > [data-test="case-evidence-file"]')
    expect(thisAttempt().map((f: { attributes: (n: string) => string | undefined }) => f.attributes('data-key'))).toEqual(['out-c2'])
    // A search narrows both groups; the earlier attempts stay folded.
    await wrapper.get('[data-test="case-evidence-search"]').setValue('b1'); await settle(3)
    expect(wrapper.get('[data-test="case-evidence-previous-summary"]').text()).toBe('이전 시도 (1)')
    expect(thisAttempt()).toHaveLength(0)
    wrapper.unmount()
  })

  it('fails closed when the listing cannot be read: no add, evidence eligibility unavailable', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    apiFake.on(`GET ${EVIDENCE}`, { kind: 'networkError' })
    const { wrapper, eligibility } = await harness()
    await clock.advance([0, 1, 2, 3, 4].reduce((total, attempt) => total + getRetryDelayMs(attempt), 0))
    await waitUntil(() => wrapper.find('[data-test="case-evidence-failure"]').exists())
    expect(eligibility.at(-1)).toBe('evidence_unavailable')
    expect(wrapper.findAll('input[type="file"]').every((input: { attributes: (n: string) => string | undefined }) => input.attributes('disabled') !== undefined)).toBe(true)
    wrapper.unmount()
    await restoreConnection(clock)
  })
})

describe('case window side windows: beside the case window, never over it', () => {
  const overlaps = (a: { x: number; width: number }, b: { x: number; width: number }) => a.x < b.x + b.width && b.x < a.x + a.width
  it('goes right at 420px when there is room', () => {
    expect(besideSpot({ x: 220, width: 640 }, 1920)).toEqual({ x: 872, width: 420, moved: null })
  })
  it('1280px screen, default case window (x=220, 640): right side narrowed to 400px, not over the case window', () => {
    const spot = besideSpot({ x: 220, width: 640 }, 1280)
    expect(spot).toEqual({ x: 872, width: 400, moved: null })
    expect(overlaps(spot, { x: 220, width: 640 })).toBe(false)
    expect(spot.x + spot.width).toBeLessThanOrEqual(1280)
  })
  it('goes left when the left has the room', () => {
    const spot = besideSpot({ x: 800, width: 640 }, 1500)
    expect(spot).toEqual({ x: 368, width: 420, moved: null })
    expect(overlaps(spot, { x: 800, width: 640 })).toBe(false)
  })
  it('moves (and on a narrow screen narrows) the case window when neither side has 280px', () => {
    for (const viewport of [900, 1000, 1100]) {
      const spot = besideSpot({ x: 220, width: 640 }, viewport)
      expect(spot.moved).not.toBeNull()
      expect(overlaps(spot, spot.moved!)).toBe(false)
      expect(spot.width).toBeGreaterThanOrEqual(280)
      expect(spot.x + spot.width).toBeLessThanOrEqual(viewport)
      expect(spot.moved!.x).toBeGreaterThanOrEqual(8)
    }
  })
  it('never overlaps for any case window place on common screens', () => {
    for (const viewport of [1024, 1280, 1366, 1440, 1920]) for (let x = 0; x <= viewport - 640; x += 37) {
      const spot = besideSpot({ x, width: 640 }, viewport)
      expect(overlaps(spot, spot.moved ?? { x, width: 640 })).toBe(false)
    }
  })
})
