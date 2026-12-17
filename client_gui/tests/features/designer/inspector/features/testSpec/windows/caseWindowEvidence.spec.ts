// The case window's evidence: one fixed row per kind, the kind's modeless evidence window (search, delete, add), and the side
// windows that stay beside the case window and never over it.
import { beforeEach, describe, expect, it } from 'vitest'
import { downloadCapture } from '@testkit/browser/downloadCapture'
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

async function harness(open: Kind[] = [], caseId = ref('TC-1'), locked = ref(false)) {
  const eligibility: (string | null)[] = []
  let changed = 0
  let model!: TestEvidence
  const Host = defineComponent({
    setup() {
      model = useTestEvidence(() => ({ tsId: 'ts', caseId: caseId.value, flowId: 'flow-1', revision: 1 }), {
        eligibility: (value) => { eligibility.push(value) }, changed: () => { changed++ }, locked: () => locked.value,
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

  it('turns add and delete off while the view is locked (an archived Flow), and lists the files as before', async () => {
    stored = many('output', 2)
    const post = serveEvidence()
    const locked = ref(true)
    const { wrapper, model } = await harness(['output'], ref('TC-1'), locked)
    await settle(3)
    expect(wrapper.findAll('[data-test="case-evidence-file"]')).toHaveLength(2)
    expect(wrapper.get('[data-test="case-evidence-add-output"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-test="case-evidence-window-add"]').attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('[data-test="case-evidence-delete"]').every((b: { attributes: (name: string) => string | undefined }) => b.attributes('disabled') !== undefined)).toBe(true)
    // the model refuses too (a drop, or a call from elsewhere): nothing is uploaded or deleted.
    await model().upload([new File(['x'], 'x.txt')], 'output'); await model().remove(stored[0]!); await settle(3)
    expect(post.requests).toHaveLength(0)
    expect(stored).toHaveLength(2)
    locked.value = false; await settle(1)
    expect(wrapper.get('[data-test="case-evidence-add-output"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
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
    const { wrapper, model, eligibility } = await harness(['log'])
    await settle(3)
    const judged = eligibility.length
    const gate = apiFake.hold()
    apiFake.on(`GET ${EVIDENCE}`, gate.reply)
    void model().refresh(); await settle(2)
    expect(wrapper.get('[data-test="case-evidence-count-log"]').text()).toBe('3')
    // the case's last pass judgment stays while it is read again (no "unavailable" in between).
    expect(eligibility).toHaveLength(judged)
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

describe('the conversation\'s own image viewer keeps its behaviour (zoom is opt-in)', () => {
  it('a wheel turn or a double-click leaves the picture as it was', async () => {
    const { default: ImageViewer } = await import('@/features/conversation/ImageViewer.vue')
    const { wrapper } = await mountApp(ImageViewer, { props: { images: [{ id: 'a', url: 'blob:a', name: 'a.png' }], index: 0 }, stubs: { teleport: true } })
    const viewer = wrapper.get('[data-test="tl-image-viewer"]'), pic = wrapper.get('[data-test="tl-image-full"]')
    const event = new WheelEvent('wheel', { deltaY: -400, bubbles: true, cancelable: true })
    viewer.element.dispatchEvent(event)
    await pic.trigger('dblclick')
    expect(event.defaultPrevented).toBe(false)
    expect(pic.attributes('style')).toBeUndefined()
    wrapper.unmount()
  })
})

describe('evidence image thumbnails open the conversation image viewer', () => {
  const image = (key: string) => ({ key, filename: `${key}.png`, download_url: `/d/${key}`, preview_url: `/p/${key}`, test_evidence: { kind: 'output' as Kind, attempt: 1 } })
  beforeEach(() => {
    stored = [image('shot-1'), image('shot-2'), image('shot-3')]
    downloadCapture()
    apiFake.on(`GET ${EVIDENCE}`, () => apiFake.ok(listingBody()))
    apiFake.on('GET /api/v1/documents/:doc/test-spec/evidence/:key/preview', (request) =>
      apiFake.ok(stored.some(f => request.path.includes('/' + f.key + '/') && f.filename.endsWith('.png'))
        ? { kind: 'image', download: true } : { kind: 'text', text: 'head' }))
    apiFake.on('GET /api/v1/documents/:doc/test-spec/evidence/:key/download', apiFake.ok(new Blob(['png'], { type: 'image/png' })))
  })
  const key = (event: string) => document.dispatchEvent(new KeyboardEvent('keydown', { key: event, bubbles: true }))

  it('🔍 thumbnails; a click opens the large view of that image, ← → walk this window\'s images, Esc closes', async () => {
    const { wrapper } = await harness(['output'])
    await settle(3)
    const keys = wrapper.findAll('[data-test="case-evidence-file"]').map(f => f.attributes('data-key'))
    const thumbs = wrapper.findAll('[data-test="case-evidence-thumb"]')
    expect(thumbs).toHaveLength(3)
    expect(thumbs[0].text()).toContain('🔍')
    expect(wrapper.find('[data-test="tl-image-viewer"]').exists()).toBe(false)
    const shown = () => wrapper.get('[data-test="tl-image-download"]').attributes('download')
    await thumbs[1].trigger('click')
    expect(wrapper.find('[data-test="tl-image-viewer"]').exists()).toBe(true)
    expect(shown()).toBe(`${keys[1]}.png`)
    key('ArrowRight'); await settle(3)
    expect(shown()).toBe(`${keys[2]}.png`)
    key('ArrowLeft'); await settle(3)
    expect(shown()).toBe(`${keys[1]}.png`)
    key('ArrowLeft'); await settle(3)
    expect(shown()).toBe(`${keys[0]}.png`)
    key('Escape'); await settle(3)
    expect(wrapper.find('[data-test="tl-image-viewer"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('← → also reach the other evidence kinds of the same case (this window\'s kind first)', async () => {
    const shot = (name: string, kind: Kind) => ({ key: name, filename: `${name}.png`, download_url: `/d/${name}`, preview_url: `/p/${name}`, test_evidence: { kind, attempt: 1 } })
    stored = [shot('in-1', 'input'), shot('log-1', 'log'), shot('out-1', 'output'), shot('out-2', 'output')]
    const { wrapper } = await harness(['output'])
    await settle(3)
    const shown = () => wrapper.get('[data-test="tl-image-download"]').attributes('download')
    await wrapper.findAll('[data-test="case-evidence-thumb"]')[0].trigger('click'); await settle(3)
    // newest first within a kind: out-2, out-1; then the input image, then the log image
    expect(shown()).toBe('out-2.png')
    key('ArrowRight'); await settle(3); expect(shown()).toBe('out-1.png')
    key('ArrowRight'); await settle(3); expect(shown()).toBe('in-1.png')
    key('ArrowRight'); await settle(3); expect(shown()).toBe('log-1.png')
    key('ArrowRight'); await settle(3); expect(shown()).toBe('out-2.png')
    wrapper.unmount()
  })

  it('the wheel zooms, a double-click or 1 toggles 1:1, another picture starts fitted again, Esc closes', async () => {
    const { wrapper } = await harness(['output'])
    await settle(3)
    await wrapper.findAll('[data-test="case-evidence-thumb"]')[0].trigger('click'); await settle(3)
    const pic = () => wrapper.get('[data-test="tl-image-full"]')
    const scale = () => Number(/scale\(([\d.]+)\)/.exec(pic().attributes('style') ?? '')?.[1] ?? '1')
    expect(scale()).toBe(1)
    const wheel = (deltaY: number) => wrapper.get('[data-test="tl-image-viewer"]').element.dispatchEvent(new WheelEvent('wheel', { deltaY, bubbles: true, cancelable: true }))
    wheel(-400); await settle(3)
    expect(scale()).toBeGreaterThan(1)
    wheel(5000); await settle(3)
    expect(scale()).toBe(1)
    // the picture is 250px wide on screen, 1000px in itself: 1:1 is 4x
    Object.defineProperty(pic().element, 'offsetWidth', { configurable: true, value: 250 })
    Object.defineProperty(pic().element, 'naturalWidth', { configurable: true, value: 1000 })
    await pic().trigger('dblclick')
    expect(scale()).toBe(4)
    await pic().trigger('dblclick')
    expect(scale()).toBe(1)
    Object.defineProperty(pic().element, 'offsetWidth', { configurable: true, value: 250 })
    Object.defineProperty(pic().element, 'naturalWidth', { configurable: true, value: 1000 })
    key('1'); await settle(3)
    expect(scale()).toBe(4)
    key('ArrowRight'); await settle(3)
    expect(scale()).toBe(1)
    key('Escape'); await settle(3)
    expect(wrapper.find('[data-test="tl-image-viewer"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('a text file has no thumbnail to press', async () => {
    stored = [file('log-1', 'output')]
    const { wrapper } = await harness(['output'])
    await settle(3)
    expect(wrapper.findAll('[data-test="case-evidence-thumb"]')).toHaveLength(0)
    wrapper.unmount()
  })
})
