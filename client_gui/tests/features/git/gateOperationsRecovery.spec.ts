import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h, provide } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import GitPushErrorWindow from '@/features/git/GitPushErrorWindow.vue'
import GitPushFailureCard from '@/features/git/GitPushFailureCard.vue'
import { GATE_OPERATIONS_CONTEXT, useGateOperations, type GateOperations } from '@/features/git/gateOperations'
import { GIT_PANEL_CONTEXT } from '@/features/git/gitSession'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { GIT_GROUP_ID, GIT_PROJECT_ID } from '@testkit/seed/features/git/gitSourceFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { recoveryRequests, serveGateRun, wireRun, type GateRunState } from '@testkit/seed/features/git/gateRunReplies'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The gate operations of a parked push: the recovery actions, the evidence the person opened, and the notices.

registerAppMessages(i18n)
installInspectorFeatureMessages()

const RUN_PATH = '/api/v1/runs/r1/nodes/g1/gate-decisions/d1'

/** A parked gate block as the server sends it; `recovery` and `gate` override the fields given. */
const node = (recovery: Record<string, unknown> = {}, gate: Record<string, unknown> = {}) => ({
  nodeKey: 'g1',
  status: 'open',
  attemptId: 'a1',
  gate: {
    decision_in_progress: true,
    can_decide: false,
    settings_locked: true,
    archived: false,
    recovery_reset_required: false,
    decision: { decision_id: 'd1', status: 'recovery_required', effects: [{ phase: 'push', status: 'unknown', sha_after: 'abc' }] },
    job: { job_id: 'j1', status: 'recovery_required', phase: 'push' },
    recovery: {
      decision_id: 'd1',
      decision_version: 7,
      status: 'recovery_required',
      retryable: true,
      cancelable: false,
      resolvable: true,
      evidence_version: 4,
      evidence_refs: ['d1/push@2'],
      phase: 'push',
      error_code: 'push_timeout',
      ...recovery,
    },
    ...gate,
  },
})

let box: { current: GateRunState } = { current: { runId: 'r1', status: 'idle', nodes: [] } }
let jobs: GateOperations
let wrapper: VueWrapper
let readOnly = false
let closed = 0

async function show(withFailureCard = false, locale: 'ko' | 'en' | 'ja' = 'ko') {
  const mounted = await mountApp(
    defineComponent({
      setup() {
        jobs = useGateOperations(
          () => GIT_PROJECT_ID,
          () => GIT_GROUP_ID,
          () => readOnly,
        )
        provide(GATE_OPERATIONS_CONTEXT, jobs)
        provide(GIT_PANEL_CONTEXT, {
          session: { state: { pushFailure: null }, closeWindow: () => { closed += 1 }, setWindowMinimized: () => undefined },
        } as never)
        return () =>
          h('div', [
            h(GitPushErrorWindow, {
              win: { id: `gate-job:${GIT_GROUP_ID}`, kind: 'push-error', title: 'Git job', minimized: false, groupId: GIT_GROUP_ID, mergeId: null },
              operation: jobs.selected.value,
            }),
            withFailureCard && jobs.selected.value ? h(GitPushFailureCard, { operation: jobs.selected.value }) : null,
          ])
      },
    }),
    { stubs: { ModelessShell: { template: '<div><slot /></div>' } }, locale },
  )
  wrapper = mounted.wrapper
  await settle(2)
  jobs.select(jobs.operations.value[0]!)
  await settle(2)
  return wrapper
}

beforeEach(() => {
  readOnly = false
  closed = 0
  box = { current: { runId: 'r1', status: 'idle', nodes: [node()] } }
  serveGateRun(box, () => {
    box.current = { ...box.current, nodes: [] }
    return apiFake.ok({ run: wireRun(box.current) })
  })
})

describe('existing Git operation details', () => {
  it.each(['retry', 'cancel'])('routes the common %s action using the server flags and version', async (action) => {
    box.current = { ...box.current, nodes: [node({ cancelable: action === 'cancel' })] }
    const w = await show()
    expect(w.get('[data-test="git-job-evidence"]').text()).toContain('j1')
    await w.get(`[data-test="git-job-${action}"]`).trigger('click')
    await settle(2)
    const last = recoveryRequests().at(-1)!
    expect(last.path).toBe(`${RUN_PATH}/${action}`)
    expect(last.body).toEqual({ request_id: expect.any(String), expected_decision_version: 7 })
    expect(closed).toBeGreaterThan(0)
  })

  it.each([
    ['effects_confirmed', 'resolve'],
    ['abandon', 'abandon'],
  ])('requires review and a reason before %s, and sends the reviewed evidence snapshot', async (resolution, test) => {
    const w = await show()
    expect(w.get(`[data-test="git-job-${test}"]`).attributes('disabled')).toBeDefined()
    // A later read cannot silently replace the evidence the person opened.
    box.current = { ...box.current, nodes: [node({ decision_version: 8, evidence_version: 5, evidence_refs: ['d1/push@3'] })] }
    await jobs.reload()
    await settle(2)
    await w.get('[data-test="git-job-reviewed"]').setValue(true)
    await w.get('[data-test="git-job-reason"]').setValue('remote result reviewed')
    await w.get(`[data-test="git-job-${test}"]`).trigger('click')
    await settle(2)
    expect(recoveryRequests().at(-1)!.body).toEqual({
      request_id: expect.any(String),
      expected_decision_version: 7,
      resolution,
      reason: 'remote result reviewed',
      evidence_version: 4,
      evidence_refs: ['d1/push@2'],
    })
  })

  it('uses recorded target restrictions and local effects in recovery without disabling the existing retry', async () => {
    box.current = {
      ...box.current,
      nodes: [
        node(
          { error_code: 'push_rejected' },
          {
            decision: {
              decision_id: 'd1',
              status: 'recovery_required',
              effects: [
                { phase: 'merge', status: 'succeeded', sha_after: 'local-merge' },
                { phase: 'push', status: 'unknown', sha_after: 'abc' },
              ],
              settings: {
                shown: { merge_target_branch: 'release/local' },
                effective: { merge_mode: 'merge', push: true },
                target_basis: { target_branch: 'release/local', unmerge_supported: false, warnings: ['unmerge_unsupported_for_non_base_target'] },
              },
            },
          },
        ),
      ],
    }
    const w = await show()
    expect(w.get('[data-test="gate-summary-target"]').text()).toBe('release/local')
    expect(w.find('[data-test="gate-summary-unmerge"]').exists()).toBe(false)
    expect(w.text()).not.toContain('병합 취소 미지원')
    expect(w.get('[data-test="gate-summary-error"]').text()).toBe('원격 갱신 거절 · 로컬 반영 보존')
    expect(w.get('[data-test="git-job-retry"]').attributes('disabled')).toBeUndefined()
    expect(recoveryRequests()).toHaveLength(0)
  })

  it.each(['ko', 'en', 'ja'] as const)('names the conflict review and automatic refresh while retry is blocked in %s', async (locale) => {
    box.current = {
      ...box.current,
      nodes: [
        node(
          { retryable: false, error_code: 'merge_conflict' },
          { job: { job_id: 'j1', status: 'recovery_required', phase: 'push', phase_note: 'gate_conflict' } },
        ),
      ],
    }
    const w = await show(true, locale)
    expect(w.get('[data-test="git-retry-blocked"]').text()).toBe(i18n.global.t('gui.git.gate_job.retry_blocked_conflict'))
    expect(w.get('[data-test="git-push-retry"]').attributes('disabled')).toBeDefined()
    expect(recoveryRequests()).toHaveLength(0)
  })

  it('does not offer no-effect cancellation for partial or unknown effects', async () => {
    const w = await show()
    expect(w.get('[data-test="git-job-cancel"]').attributes('disabled')).toBeDefined()
    expect(await jobs.act('cancel')).toBe(false)
    expect(recoveryRequests()).toHaveLength(0)
  })

  it('gets the run before resending the identical recovery request after network loss', async () => {
    let attempts = 0
    serveGateRun(box, () => {
      attempts += 1
      if (attempts === 1) return networkError()
      box.current = { ...box.current, nodes: [] }
      return apiFake.ok({ run: wireRun(box.current) })
    })
    const w = await show()
    const clock = fakeClock(Date.now())
    apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
    const before = apiFake.requests.length
    await w.get('[data-test="git-job-retry"]').trigger('click')
    await clock.advance(60_000)
    await restoreConnection(clock)
    await settle(2)
    expect(apiFake.requests.slice(before).filter(request => request.path !== '/auth/connection-check').map((request) => `${request.method} ${request.path}`)).toEqual([
      `POST ${RUN_PATH}/retry`,
      'GET /api/v1/flows/' + GIT_GROUP_ID + '/runs/current',
      `POST ${RUN_PATH}/retry`,
    ])
    const [first, second] = recoveryRequests()
    expect(second!.body).toEqual(first!.body)
  })

  it.each(['ko', 'en', 'ja'] as const)('renders an unknown notice in both the failure card and the detail window in %s', async (locale) => {
    const w = await show(true, locale)
    jobs.notice.value = 'unregistered_internal_failure'
    await settle(2)
    const message = i18n.global.t('gui.inspector.checkSettings.target.operation_unknown')
    expect(w.get('[data-test="git-push-card"] [data-test="git-notice"]').text()).toBe(message)
    expect(w.get('[data-test="git-push-window"] [role="alert"]').text()).toBe(message)
    expect(w.text()).not.toContain('unregistered_internal_failure')
    expect(w.get('[data-test="git-job-evidence"]').text()).toContain('push_timeout')
    expect(w.get('[data-test="git-push-retry"]').attributes('disabled')).toBeUndefined()
    expect(recoveryRequests()).toHaveLength(0)
  })

  it('keeps common controls read only and rejects a version refusal without synthesizing completion', async () => {
    const w = await show()
    readOnly = true
    expect(await jobs.act('retry')).toBe(false)
    expect(recoveryRequests()).toHaveLength(0)
    readOnly = false
    serveGateRun(box, () => httpError(409, { error: { code: 'gate_context_changed' } }))
    await w.get('[data-test="git-job-retry"]').trigger('click')
    await settle(2)
    expect(jobs.selected.value?.gate.decision_in_progress).toBe(true)
    expect(jobs.notice.value).toBe('gate_context_changed')
    expect(closed).toBe(0)
  })
})
