import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { httpError, networkError } from '@testkit/network/httpErrors'
import {
  SEQUENCE_NODES,
  SEQUENCE_ROOT,
  movedTarget,
  saveBodyOf,
  sequenceTarget,
  serveSequenceSettings,
} from '@testkit/seed/features/designer/inspector/features/settings/sequenceSettingsServer'
import {
  choose,
  hintOf,
  isDisabled,
  mountSettingsTab,
  optionLabels,
  runSelect,
  selectOf,
  valueOf,
} from '@testkit/seed/features/designer/inspector/features/settings/sequenceSettingsScreen'
import { settle } from '@testkit/time/settle'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'

const { started: STARTED, report: REPORT, pending: PENDING } = SEQUENCE_NODES

describe('settings tab on a sequence step: reading', () => {
  it('reads the Flow’s rows once and shows the Node’s row in the v7 form: no row line, no save button, no hop block', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    expect(server.graph.requests).toHaveLength(1)
    expect(server.sequence.requests).toHaveLength(1)
    expect(server.sequence.requests[0]!.query.doc_id).toBe(SEQUENCE_ROOT)
    expect(server.choices.requests.map((request) => request.query.project)).toContain('flowgate')
    expect(apiFake.requests.some((request) => request.path.endsWith('/settings'))).toBe(false)
    expect(w.get('[data-test="inspector-settings"]').attributes('data-source')).toBe('sequence')
    for (const gone of ['settings-row', 'settings-row-state', 'settings-save', 'settings-saved', 'settings-reason', 'settings-hop', 'settings-done-values']) {
      expect(w.find(`[data-test="${gone}"]`).exists(), gone).toBe(false)
    }
    expect(w.text()).not.toContain('6단계')
    expect(w.text()).not.toContain('시작 전')
    expect(w.text()).not.toContain('저장')
    // v7 execSettings order: instruction · execution settings (no progress-after-review row, no instruction AI on a v0.1 step).
    expect(
      w.findAll('[data-test="inspector-run-settings"], [data-test="settings-instruction"], [data-test="settings-policy"], [data-test="settings-instruction-ai"]').map((el) => el.attributes('data-test')),
    ).toEqual(['settings-instruction', 'inspector-run-settings'])
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
    expect(valueOf(w, 'reviewCount')).toBe('2')
    expect(valueOf(w, 'reviewer')).toBe('aip_sonnet')
    expect(optionLabels(w, 'provider')).toEqual(['프로젝트 기본 AI', 'Claude Opus', 'Claude Sonnet', 'Claude Haiku'])
    expect(optionLabels(w, 'reviewCount')).toEqual(['통과할 때까지', '안 함', '1회', '2회', '3회'])
    for (const name of ['provider', 'reviewCount', 'reviewer'] as const) expect(isDisabled(selectOf(w, name))).toBe(false)
  })

  it('the v7 items a sequence row cannot hold are drawn off, the reason a tooltip, no sentence on screen', async () => {
    serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    expect(isDisabled(runSelect(w, 'restart'))).toBe(true)
    expect(hintOf(runSelect(w, 'restart'))).toBe('이 단계에는 저장되지 않음')
    await w.get('[data-test="inspector-run-settings-advanced"]').trigger('click')
    // The time limit is a [number][unit] box; its unit select stands for it here.
    for (const field of ['time_limit_sec-unit', 'time_limit_sec-amount', 'review_basis']) {
      const control = field === 'time_limit_sec-amount' ? w.find('input[data-test="inspector-run-settings-time_limit_sec-amount"]') : runSelect(w, field)
      expect(isDisabled(control), field).toBe(true)
      expect(hintOf(control), field).toBe('이 단계에는 저장되지 않음')
    }
    for (const option of w.get('[data-test="settings-instruction-switch"]').findAll('[data-test="inspector-segment-option"]')) {
      expect(option.attributes('disabled')).toBeDefined()
      expect(option.attributes('title')).toBe('이 단계에는 저장되지 않음')
    }
    expect(w.text()).not.toContain('미연결')
    expect(w.text()).not.toContain('저장되지 않음')
  })

  it('a stored AI that is no longer offered stays shown, marked', async () => {
    const server = serveSequenceSettings()
    server.state.rows[2] = { ...server.state.rows[2]!, provider_id: 'aip_gone', provider_display_name: 'Old AI', provider_registered: false }
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    expect(valueOf(w, 'provider')).toBe('aip_gone')
    expect(optionLabels(w, 'provider').at(-1)).toBe('Old AI (없는 AI)')
  })

  it('a done row (its result approved): the same form with the stored values, off, its reason a tooltip — no value list', async () => {
    const server = serveSequenceSettings()
    server.state.rows[0] = { ...server.state.rows[0]!, review_count: -1, reviewer_provider_id: 'aip_sonnet', reviewer_provider_display_name: 'Claude Sonnet' }
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(STARTED))
    expect(w.find('[data-test="settings-done-values"]').exists()).toBe(false)
    expect(w.find('[data-test="inspector-lock-note"]').exists()).toBe(false)
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
    expect(valueOf(w, 'reviewCount')).toBe('-1')
    expect(valueOf(w, 'reviewer')).toBe('aip_sonnet')
    for (const name of ['provider', 'reviewCount', 'reviewer'] as const) {
      expect(isDisabled(selectOf(w, name))).toBe(true)
      expect(hintOf(selectOf(w, name))).toBe('완료된 단계')
    }
    expect(w.text()).not.toContain('완료')
  })

  it('an in-progress row (result not approved yet): the values under one 🔒 Running line, locked', async () => {
    const server = serveSequenceSettings()
    server.state.rows[0] = { ...server.state.rows[0]!, status: 'in_progress' }
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(STARTED))
    expect(w.find('[data-test="inspector-lock-note"]').text()).toBe('🔒 실행 중')
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
    for (const name of ['provider', 'reviewCount', 'reviewer'] as const) expect(isDisabled(selectOf(w, name))).toBe(true)
    expect(w.get('[data-test="inspector-run-settings"]').classes()).toContain('is-locked')
    expect(w.get('[data-test="settings-instruction"]').classes()).toContain('is-locked')
  })

  it('a protected pending report row (after a started instruction) can be set', async () => {
    serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(REPORT))
    expect(isDisabled(selectOf(w, 'provider'))).toBe(false)
  })

  it('review count "none" is saved at once; the reviewer is then off with its reason as a tooltip', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    await choose(w, 'reviewCount', '0')
    expect(server.save.requests).toHaveLength(1)
    expect(saveBodyOf(server.save.requests[0]!).items[2]).toMatchObject({ review_count: 0 })
    const moved = server.state.rows.find((stored) => stored.type === 'T' && stored.item_seq > 7)!
    await w.setProps({ target: movedTarget(PENDING, moved.item_id) })
    await settle(3)
    expect(isDisabled(selectOf(w, 'reviewer'))).toBe(true)
    expect(hintOf(selectOf(w, 'reviewer'))).toBe('검수 안 함 · 검수 AI 쓰지 않음')
    expect(w.find('[data-test="settings-reviewer-reason"]').exists()).toBe(false)
  })

  it.each([
    ['403', httpError(403, { error: 'forbidden' }), '볼 권한이 없습니다.'],
    ['404', httpError(404, { error: 'doc_not_found' }), '플로우나 문서를 찾을 수 없습니다.'],
    ['400 sequence_not_decided', httpError(400, { error: 'sequence_not_decided' }), '결정된 워크플로가 없습니다.'],
    ['network', networkError(), '서버에 연결하지 못했습니다.'],
    ['500', httpError(500, { error: 'internal_error' }), '설정을 불러오지 못했습니다.'],
  ])('a failed read (%s): the read failure icon (why: its tooltip, no text on screen) with a retry that reads again', async (label, refusal, text) => {
    const clock = fakeClock()
    fixedRandom(0)
    const server = serveSequenceSettings()
    const attempts = label === 'network' ? 6 : 1
    server.refuse('sequence', refusal, attempts)
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    if (label === 'network') {
      await clock.advance(10_000) // initial GET and all five bounded transport retries
      await settle(3)
    }
    expect(server.sequence.requests).toHaveLength(attempts)
    const failure = w.get('[data-test="inspector-read-failure"]')
    expect(failure.text()).toBe('')
    expect(failure.get('[data-test="inspector-failure-icon"]').attributes('title')).toBe(text)
    expect(failure.get('[data-test="inspector-read-retry"]').attributes('title')).toBe('다시 시도')
    // A recovered connection broadcasts a resync; ordinary HTTP failures instead use the explicit retry.
    if (label === 'network') {
      await restoreConnection(clock)
      await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    } else await w.find('[data-test="inspector-read-retry"]').trigger('click')
    await settle(3)
    expect(server.sequence.requests).toHaveLength(attempts + 1)
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
  })
})

describe('settings tab on a sequence step: reading guards', () => {
  it('an AI run on the Flow: shown, everything off with the AI running reason as a tooltip', async () => {
    const server = serveSequenceSettings()
    server.state.running = true
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    expect(isDisabled(selectOf(w, 'provider'))).toBe(true)
    expect(hintOf(selectOf(w, 'provider'))).toBe('AI 실행 중')
  })

  it('a disposed group (root document read): everything off with the disposed reason', async () => {
    const server = serveSequenceSettings()
    server.state.disposed = true
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    expect(server.document.requests.map((request) => request.path)).toContain(`/api/v1/documents/${SEQUENCE_ROOT}`)
    expect(hintOf(selectOf(w, 'provider'))).toBe('폐기된 그룹')
  })

  it('a failed guard read does not block (the server refuses on the same facts)', async () => {
    const server = serveSequenceSettings()
    // The guards fail while transport is still connected; a disconnected app has its own global gate.
    server.refuse('run', httpError(500, { error: 'internal_error' }), 'always')
    server.refuse('document', httpError(500, { error: 'internal_error' }), 'always')
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    expect(server.run.requests).toHaveLength(1)
    expect(server.document.requests).toHaveLength(1)
    expect(isDisabled(selectOf(w, 'provider'))).toBe(false)
  })

  it('read-only revision (a v0.1 target never has it; the rule is the shared one): everything off with its reason', async () => {
    serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING, { readOnly: 'revision' }))
    expect(isDisabled(selectOf(w, 'provider'))).toBe(true)
    expect(hintOf(selectOf(w, 'provider'))).toBe('확정된 리비전 보기 · 읽기 전용')
  })
})
