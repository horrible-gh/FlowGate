import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import { contextMenuMessages } from '@/features/designer/contextMenu/messages'
import { apiFake } from '@testkit/network/apiFake'
import { branchOptions } from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import {
  OPTIONS_ROUTE, PATCH_ROUTE, WORK_BASE_ROUTE, allReads, baseView, choose, click, el, openBase, optionReads, refused, saves, serveBase,
  state, workBaseReads,
} from '@testkit/seed/features/designer/fileMenu/flowBaseBranchDialog'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  serveBase()
})
afterEach(() => {
  setCurrentUser(null)
})

describe('authoritative read and four states', () => {
  it('only GETs the setting first, then enables candidates and blocks unchanged or empty save', async () => {
    const read = apiFake.hold()
    const opts = apiFake.hold()
    apiFake.on(WORK_BASE_ROUTE, read.reply)
    apiFake.on(OPTIONS_ROUTE, opts.reply)
    await openBase()
    await settle()
    expect(state()).toBe('loading')
    expect(el('save')).toBeNull()
    expect(allReads()).toHaveLength(1)
    read.release(apiFake.ok(baseView()))
    await settle(3)
    expect(optionReads()).toHaveLength(1)
    expect(el('save')).toBeNull()
    opts.release(apiFake.ok(branchOptions(['main', 'feature'], 'main')))
    await settle(3)
    expect(state()).toBe('editable')
    expect(el<HTMLButtonElement>('save')!.disabled).toBe(true)
    await choose('main')
    expect(el<HTMLButtonElement>('save')!.disabled).toBe(true)
    await choose()
    expect(el<HTMLButtonElement>('save')!.disabled).toBe(false)
    expect(saves()).toEqual([]) // no autosave
  })

  it.each([
    [null, false, '변경 권한이 없습니다'],
    ['disposed', true, '폐기된 Flow입니다'],
    ['git_disabled', true, 'Git을 사용하지 않습니다'],
    ['checkout_unavailable', true, '기준 체크아웃을 사용할 수 없습니다'],
    ['history_locked', true, '작업 이력이 있어 변경할 수 없습니다'],
    ['provision_busy', true, '준비 중'],
  ])('read-only reason %s and can_edit %s never reads options', async (reason, can_edit, text) => {
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView({ reason, can_edit, git_enabled: reason !== 'git_disabled', work_base_editable: reason === null })))
    await openBase()
    await settle(3)
    expect(state()).toBe('readonly')
    expect(el('message')!.textContent).toBe(text)
    expect(el('current')!.textContent).toContain('main')
    expect(el('save')).toBeNull()
    expect(optionReads()).toHaveLength(0)
    await settle(3)
    expect(allReads()).toHaveLength(1) // provision_busy has no automatic polling
  })

  it.each([403, 500])('read failure %s shows error and explicit refresh', async (status) => {
    // A permission refusal may trigger an actor refresh; the endpoint stays refused until the test explicitly recovers it.
    apiFake.on(WORK_BASE_ROUTE, refused(status))
    await openBase()
    await settle(3)
    expect(state()).toBe('error')
    expect(el('save')).toBeNull()
    expect(optionReads()).toHaveLength(0)
    expect(el('message')!.textContent).toBe(status === 403 ? '조회 권한이 없습니다' : '현재 기준을 불러오지 못했습니다')
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView()))
    await click('retry')
    expect(state()).toBe('editable')
  })

  it.each([403, 500])('options failure %s keeps the current ref read-only', async (status) => {
    apiFake.on(OPTIONS_ROUTE, refused(status))
    await openBase()
    await settle(3)
    expect(state()).toBe('readonly')
    expect(el('save')).toBeNull()
    expect(el('current')!.textContent).toContain('main')
    expect(el('message')!.textContent).toBe(status === 403 ? '후보 조회 권한 없음' : '후보를 불러오지 못했습니다')
    expect(el('retry')).not.toBeNull()
  })
})

describe('explicit optimistic save and invalidation', () => {
  it.each([null, 'main'])('sends exact stored expected %s, deduplicates clicks and invalidates only the target project', async (original) => {
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView({ work_base_ref: original })))
    const pending = apiFake.hold()
    apiFake.on(PATCH_ROUTE, pending.reply)
    const w = await openBase()
    await settle(3)
    const store = useProjectStore()
    await store.loadWorkBaseOptions('other')
    await choose()
    const button = el('save')!
    button.click()
    button.click()
    await settle()
    expect(saves()).toHaveLength(1)
    expect(saves()[0].path).toBe('/api/v1/groups/p.m.1/work-base')
    expect(saves()[0].body).toEqual({ work_base_ref: 'feature', expected_work_base_ref: original })
    pending.release(apiFake.ok({}))
    await settle(3)
    expect(w.emitted('saved')).toHaveLength(1)
    expect(w.emitted('close')).toHaveLength(1)
    const count = optionReads().length
    await store.loadWorkBaseOptions('other')
    expect(optionReads()).toHaveLength(count)
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(count + 1)
    await w.setProps({ open: false })
    await w.setProps({ open: true })
    await settle(3)
    expect(workBaseReads()).toHaveLength(2)
  })

  it.each([
    ['group_disposed', '폐기된 Flow입니다'], ['group_work_base_git_disabled', 'Git을 사용하지 않습니다'],
    ['group_work_base_checkout_unavailable', '기준 체크아웃을 사용할 수 없습니다'],
    ['group_work_base_locked', '작업 이력이 있어 변경할 수 없습니다'],
    ['group_work_base_remote_only', '로컬 브랜치를 선택하세요'], ['group_work_base_internal', '내부 브랜치는 사용할 수 없습니다'],
    ['group_work_base_changed', '기준이 변경됐습니다. 재조회 후 다시 선택하세요'], ['group_work_base_busy', '준비 중'],
  ])('409 %s has its own message, refresh and requires a new choice', async (code, text) => {
    apiFake.on(PATCH_ROUTE, refused(409, code))
    await openBase()
    await settle(3)
    await choose()
    await click('save')
    expect(state()).toBe('readonly')
    expect(el('message')!.textContent).toBe(text)
    expect(el('save')).toBeNull()
    expect(allReads()).toHaveLength(2)
    await click('retry')
    expect(state()).toBe('editable')
    expect(el<HTMLSelectElement>('choice')!.value).toBe('')
    expect(el<HTMLButtonElement>('save')!.disabled).toBe(true)
    expect(saves()).toHaveLength(1)
  })

  it('handles PATCH string 403 with no second save', async () => {
    apiFake.on(PATCH_ROUTE, refused(403))
    await openBase()
    await settle(3)
    await choose()
    await click('save')
    expect(state()).toBe('readonly')
    expect(el('message')!.textContent).toBe('변경 권한이 없습니다')
    expect(el('save')).toBeNull()
  })

  it('failed save preserves caches and a 500 permits an explicit retry', async () => {
    apiFake.on(PATCH_ROUTE, refused(500, 'group_work_base_update_failed'))
    await openBase()
    await settle(3)
    await choose()
    await click('save')
    expect(el('message')!.textContent).toBe('저장하지 못했습니다')
    expect(state()).toBe('editable')
    const count = optionReads().length
    await useProjectStore().loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(count)
  })
})

describe('scope generations', () => {
  it('ignores GET results after switching Flow and project', async () => {
    const old = apiFake.hold()
    apiFake.on(WORK_BASE_ROUTE, old.reply)
    const w = await openBase()
    await settle()
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView({ group_id: 'q.m.2', project_id: 'q', effective_work_base_ref: 'q-base' })))
    await w.setProps({ groupId: 'q.m.2', projectId: 'q' })
    await settle(3)
    old.release(apiFake.ok(baseView()))
    await settle(3)
    expect(el('current')!.textContent).toContain('q-base')
    expect(optionReads()).toHaveLength(1)
  })

  it('ignores candidates from a closed/reopened dialog', async () => {
    const old = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, old.reply)
    const w = await openBase()
    await settle(3)
    await w.setProps({ open: false })
    await w.setProps({ open: true, groupId: 'p.m.2' })
    // Wrong server group is an error and must never revive the old candidates.
    await settle(3)
    old.release(apiFake.ok(branchOptions(['main', 'feature'], 'main')))
    await settle(3)
    expect(state()).toBe('error')
    expect(el('choice')).toBeNull()
  })

  it('late PATCH success does not close or publish saved for another Flow', async () => {
    const pending = apiFake.hold()
    apiFake.on(PATCH_ROUTE, pending.reply)
    const w = await openBase()
    await settle(3)
    await choose()
    await click('save')
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView({ group_id: 'q.m.2', project_id: 'q' })))
    await w.setProps({ groupId: 'q.m.2', projectId: 'q' })
    await settle(3)
    pending.release(apiFake.ok({}))
    await settle(3)
    expect(w.emitted('close')).toBeUndefined()
    expect(w.emitted('saved')).toBeUndefined()
    expect(state()).toBe('editable')
  })

  it('permission/account refresh discards the old result and rechecks authority', async () => {
    const old = apiFake.hold()
    apiFake.on(WORK_BASE_ROUTE, old.reply)
    await openBase()
    await settle()
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView({ can_edit: false })))
    setCurrentUser({ username: 'bob', email: null, isAdmin: false })
    await settle(3)
    old.release(apiFake.ok(baseView()))
    await settle(3)
    expect(state()).toBe('readonly')
    expect(optionReads()).toHaveLength(0)
  })
})

describe('localized messages', () => {
  it.each(['ko', 'en', 'ja'] as const)('has localized dialog and menu keys in %s', async (locale) => {
    await openBase({}, locale)
    await settle(3)
    expect(contextMenuMessages[locale].baseBranch).toBe(i18n.global.t('gui.flow_base.title'))
    for (const key of ['options_denied', 'changed', 'busy', 'locked', 'read_failed', 'save_failed']) {
      expect(i18n.global.t('gui.flow_base.' + key)).not.toBe('gui.flow_base.' + key)
    }
  })
})
