import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h, provide } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { checkOperationErrorKey } from '@/features/document'
import GitPushErrorWindow from '@/features/git/GitPushErrorWindow.vue'
import GitPushFailureCard from '@/features/git/GitPushFailureCard.vue'
import { GATE_OPERATIONS_CONTEXT, retryOutcomeText, useGateOperations, type GateOperations } from '@/features/git/gateOperations'
import { GIT_PANEL_CONTEXT } from '@/features/git/gitSession'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { GIT_GROUP_ID, GIT_PROJECT_ID } from '@testkit/seed/features/git/gitSourceFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { recoveryRequests, serveGateRun, wireRun, type GateRunState } from '@testkit/seed/features/git/gateRunReplies'
import { settle } from '@testkit/time/settle'

// What a retry that the server accepted (202) reports while the job runs, and how the outcome reads once it is parked again.

registerAppMessages(i18n)
installInspectorFeatureMessages()

/** A gate block as the server sends it: the held decision's recovery, and the job. Parked by default. */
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
    git_active: false,
    parked: true,
    decision: { decision_id: 'd1', status: 'failed', effects: [{ phase: 'push', status: 'failed' }] },
    job: { job_id: 'j1', status: 'recovery_required', phase: 'push', last_error_code: 'push_remote_race' },
    recovery: {
      decision_id: 'd1',
      decision_version: 7,
      status: 'failed',
      retryable: true,
      cancelable: false,
      resolvable: false,
      evidence_version: 4,
      evidence_refs: ['d1/push@2'],
      phase: 'push',
      error_code: 'push_remote_race',
      ...recovery,
    },
    ...gate,
  },
})

/** The server's answer to an accepted retry: the decision is accepted at version + 1, its job pending and live. */
const accepted = (code = 'push_remote_race', version = 8) =>
  node(
    { decision_version: version, status: 'accepted', retryable: false, error_code: code },
    { git_active: true, parked: false, job: { job_id: 'j1', status: 'pending', phase: 'push', last_error_code: code } },
  )

/** The attempt failed transiently: the job waits for its next try, still live. */
const waiting = (code = 'remote_head_unknown', version = 8) =>
  node(
    { decision_version: version, status: 'accepted', retryable: false, error_code: code },
    { git_active: true, parked: false, job: { job_id: 'j1', status: 'retry_wait', phase: 'push', last_error_code: code } },
  )

/** The work gave up again: the decision failed at a later version, the job parked. */
const parkedAgain = (code: string, version = 9) =>
  node(
    { decision_version: version, status: 'failed', retryable: true, error_code: code },
    { git_active: false, parked: true, job: { job_id: 'j1', status: 'recovery_required', phase: 'push', last_error_code: code } },
  )

let box: { current: GateRunState } = { current: { runId: 'r1', status: 'idle', nodes: [] } }
let jobs: GateOperations
let wrapper: VueWrapper

async function show(locale: 'ko' | 'en' | 'ja' = 'ko') {
  const mounted = await mountApp(
    defineComponent({
      setup() {
        jobs = useGateOperations(
          () => GIT_PROJECT_ID,
          () => GIT_GROUP_ID,
          () => false,
        )
        provide(GATE_OPERATIONS_CONTEXT, jobs)
        provide(GIT_PANEL_CONTEXT, {
          session: { state: { pushFailure: null }, closeWindow: () => undefined, setWindowMinimized: () => undefined },
        } as never)
        return () =>
          h('div', [
            h(GitPushErrorWindow, {
              win: { id: `gate-job:${GIT_GROUP_ID}`, kind: 'push-error', title: 'Git job', minimized: false, groupId: GIT_GROUP_ID, mergeId: null },
              operation: jobs.selected.value,
            }),
            jobs.selected.value ? h(GitPushFailureCard, { operation: jobs.selected.value }) : null,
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

const retry = async () => {
  await jobs.act('retry')
  await settle(2)
}

/** The run as the server reads it now, with the given nodes, then a reload of the screen. */
const reloadWith = async (...nodes: unknown[]) => {
  box.current = { ...box.current, nodes: nodes as GateRunState['nodes'] }
  await jobs.reload()
  await settle(2)
}

const outcome = () => jobs.retryOutcomeOf(jobs.operations.value[0]!)
const cardText = (name: string) => wrapper.find(`[data-test="git-push-card"] [data-test="${name}"]`)

beforeEach(() => {
  box = { current: { runId: 'r1', status: 'idle', nodes: [node()] } }
  // 202, as the server answers it: accepted at version 8, the job pending and live, the earlier code still on it.
  serveGateRun(box, () => {
    box.current = { ...box.current, nodes: [accepted()] }
    return apiFake.ok({ run: wireRun(box.current) }, 202)
  })
})

describe('retry 202 outcome', () => {
  it('says nothing before any retry', async () => {
    await show()
    expect(outcome()).toBeNull()
  })

  it("the accepted retry itself is no failure: the server's 202 shape, with the earlier code still on it", async () => {
    await show()
    await retry()
    expect(recoveryRequests()).toHaveLength(1)
    const operation = jobs.operations.value[0]!
    // The version is raised, accepted, the job pending and live, and the error code still the earlier one.
    expect(operation.gate.recovery).toMatchObject({ decision_version: 8, status: 'accepted', error_code: 'push_remote_race' })
    expect(operation.gate.job?.status).toBe('pending')
    expect(operation.gate.git_active).toBe(true)
    expect(jobs.retryOutcomeOf(operation)).toBeNull()
  })

  it('a transient failure of the retry (retry_wait, another code) is no end either', async () => {
    await show()
    await retry()
    await reloadWith(waiting('remote_head_unknown'))
    expect(jobs.operations.value[0]!.gate.recovery?.error_code).toBe('remote_head_unknown')
    expect(outcome()).toBeNull()
    await reloadWith(waiting('push_timeout', 8))
    expect(outcome()).toBeNull()
  })

  it('waits while the job is live even when the decision already reads failed (a half-moved snapshot)', async () => {
    await show()
    await retry()
    await reloadWith(
      node({ decision_version: 9, status: 'failed', error_code: 'push_remote_race' }, {
        git_active: false,
        parked: true,
        job: { job_id: 'j1', status: 'running', phase: 'push', last_error_code: 'push_remote_race' },
      }),
    )
    expect(outcome()).toBeNull()
    await reloadWith(node({ decision_version: 9, status: 'failed', error_code: 'push_remote_race' }, { git_active: true, parked: false }))
    expect(outcome()).toBeNull()
  })

  it('tells an accepted retry that was parked again for the same reason, in the card and the window', async () => {
    await show()
    await retry()
    await reloadWith(accepted())
    await reloadWith(waiting('remote_head_unknown'))
    await reloadWith(parkedAgain('push_remote_race'))
    jobs.select(jobs.operations.value[0]!)
    await settle(2)
    expect(jobs.retryOutcomeOf(jobs.selected.value!)).toEqual({ kind: 'same', code: 'push_remote_race' })
    const text = '재시도는 수락됐지만 같은 이유로 다시 실패했습니다 · 원격이 계속 갱신되어 동기화 한도 초과 · 복구 대기'
    expect(cardText('git-retry-outcome').text()).toBe(text)
    expect(wrapper.get('[data-test="git-push-window"] [data-test="git-retry-outcome"]').text()).toBe(text)
  })

  it('tells an accepted retry that was parked again for another reason', async () => {
    await show()
    await retry()
    await reloadWith(parkedAgain('target_diverged'))
    jobs.select(jobs.operations.value[0]!)
    await settle(2)
    expect(jobs.retryOutcomeOf(jobs.selected.value!)).toEqual({ kind: 'changed', code: 'target_diverged' })
    expect(cardText('git-retry-outcome').text()).toBe('재시도는 수락됐지만 다른 이유로 실패했습니다 · 병합 대상 이력이 갈라짐 · 복구 대기')
  })

  it('the card shows the sync state while the retry goes on, and the outcome only once it is parked again', async () => {
    await show()
    await retry()
    await reloadWith(accepted())
    jobs.select(jobs.operations.value[0]!)
    await settle(2)
    expect(cardText('git-state').text()).toBe('자동 동기화 중')
    expect(cardText('git-retry-outcome').exists()).toBe(false)
    await reloadWith(parkedAgain('push_remote_race'))
    jobs.select(jobs.operations.value[0]!)
    await settle(2)
    expect(cardText('git-state').text()).toBe('복구 대기')
    expect(cardText('git-retry-outcome').exists()).toBe(true)
  })

  it('does not report a stale read at the version the retry was sent at, and forgets a retry whose decision ended', async () => {
    await show()
    await retry()
    await reloadWith(node({ decision_version: 7 }))
    expect(outcome()).toBeNull()
    await reloadWith()
    await reloadWith(parkedAgain('push_remote_race'))
    expect(outcome()).toBeNull()
  })

  it.each(['ko', 'en', 'ja'] as const)('has distinct same and changed texts in %s', (locale) => {
    i18n.global.locale.value = locale
    const t = i18n.global.t as unknown as (key: string) => string
    const same = retryOutcomeText({ kind: 'same', code: 'sync_unsettled' }, t)
    const changed = retryOutcomeText({ kind: 'changed', code: 'sync_unsettled' }, t)
    expect(same).not.toBe(changed)
    expect(same).not.toContain('gui.git.gate_job')
    expect(same).toContain(t('gui.inspector.checkSettings.target.sync_unsettled'))
  })
})

describe('commit mode parks a remote-ahead push, which promises no automatic sync', () => {
  // A plain push in commit mode: one refusal parks it with push_remote_ahead and no remote sync.
  const commitParked = () =>
    node({ error_code: 'push_remote_ahead' }, { job: { job_id: 'j1', status: 'recovery_required', phase: 'push', last_error_code: 'push_remote_ahead' } })

  it.each(['ko', 'en', 'ja'] as const)('the failure card names the waiting, not a sync, in %s', async (locale) => {
    box.current = { ...box.current, nodes: [commitParked()] }
    await show(locale)
    jobs.notice.value = 'push_remote_ahead'
    await settle(2)
    const t = i18n.global.t as unknown as (key: string) => string
    const notice = cardText('git-notice').text()
    expect(notice).toBe(t('gui.inspector.checkSettings.target.remote_ahead'))
    expect(notice).not.toMatch(/자동|automatic|自動/i)
    expect(cardText('git-state').text()).toBe(t('gui.inspector.checkSettings.target.parked'))
    expect(wrapper.get('[data-test="git-push-card"]').text()).not.toContain(t('gui.inspector.checkSettings.target.syncing'))
  })

  it('a retry that is refused the same way is reported without any sync promise', async () => {
    box.current = { ...box.current, nodes: [commitParked()] }
    await show()
    await retry()
    await reloadWith(parkedAgain('push_remote_ahead'))
    jobs.select(jobs.operations.value[0]!)
    await settle(2)
    const text = cardText('git-retry-outcome').text()
    expect(text).toContain('같은 이유로 다시 실패')
    expect(text).toContain('원격이 앞서 있어 반영 거절')
    expect(text).not.toMatch(/자동 동기화로/)
  })
})

describe('sync state and new codes in the failure card', () => {
  it.each([
    [{ git_active: true }, '자동 동기화 중'],
    [{ parked: true }, '복구 대기'],
  ])('shows %j as its own line', async (flags, text) => {
    box.current = { ...box.current, nodes: [node({}, flags)] }
    await show()
    expect(wrapper.get('[data-test="git-push-card"] [data-test="git-state"]').text()).toBe(text)
  })

  it('shows no state line when the server tells none', async () => {
    box.current = { ...box.current, nodes: [node({}, { git_active: undefined, parked: undefined })] }
    await show()
    expect(wrapper.find('[data-test="git-state"]').exists()).toBe(false)
  })

  it.each(['push_remote_ahead', 'push_protected', 'push_remote_race', 'target_checkout_mismatch', 'target_diverged', 'sync_unsettled', 'push_sync_conflict_aborted'])(
    'maps %s to its own text and never to the unknown one',
    async (code) => {
      const key = checkOperationErrorKey(code)
      expect(key).not.toBeNull()
      expect(key).not.toBe('target.operation_unknown')
      expect(key).not.toBe('target.target_check')
      for (const locale of ['ko', 'en', 'ja'] as const) {
        i18n.global.locale.value = locale
        expect(i18n.global.te(`gui.inspector.checkSettings.${key}`)).toBe(true)
      }
      box.current = { ...box.current, nodes: [node({ error_code: code })] }
      await show()
      jobs.notice.value = code
      await settle(2)
      expect(wrapper.get('[data-test="git-push-card"] [data-test="git-notice"]').text()).toBe(i18n.global.t(`gui.inspector.checkSettings.${key}`))
    },
  )
})
