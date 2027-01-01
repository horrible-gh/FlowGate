import { beforeEach, describe, expect, it } from 'vitest'
import GitStation from '@/features/git/GitStation.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { apiFake } from '@testkit/network/apiFake'
import { act, branch, BRANCHES, config, historyOf, menu, MERGE, movedOn, openStation, ops, popup, press, reads, sent, submit, toast, type StationScreen as Wrapper } from '@testkit/seed/features/git/stationScreen'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The small window of the Git station beside a pressed button: what it asks and every request it sends.
beforeEach(() => resetCapabilities())

const way = (w: Wrapper, id: 'out' | 'in') => w.find(`[data-way=${id}] input`).setValue()
const checked = (w: Wrapper) => w.findAll<HTMLInputElement>('[data-way] input').map((input) => input.element.checked)
const other = (w: Wrapper) => w.find<HTMLSelectElement>('[data-test=merge-other]')
const routes = (w: Wrapper) => w.findAll('[data-way]').map((row) => `${row.find('.popup-from').text()} ${row.find('.popup-to b').text()}`.replace(/\s/g, ' '))
const counts = (w: Wrapper) => w.findAll('[data-test=merge-count]').map((part) => part.text())
const stopText = (w: Wrapper) => w.find('[data-test=popup-stop]').text()
/** The rows of the graph in the colors of a merge. */
const colored = (w: Wrapper) => w.findAll('.is-merge_from, .is-merge_into').map((row) => [row.attributes('data-sha'), row.classes('is-merge_into') ? 'into' : 'from'])

describe('Git station actions', () => {
  it('creates a branch from the base whatever is picked, and reads everything again', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches', apiFake.ok({}))
    let changes = 0
    const w = await openStation({ changed: () => { changes += 1 } })
    await press(w, '[data-branch="feat/topic"] .branch-pick')
    await press(w, '[data-test=station-new]')
    expect(popup(w).find('label').text()).toBe('이름')
    expect(w.findAll('[data-test=branch-source] option').map((option) => option.text())).toEqual(['main (기준)', 'feat/topic', 'held', 'odd'])
    expect(w.find<HTMLButtonElement>('[data-test=popup-submit]').element.disabled).toBe(true)
    await w.find('[data-test=branch-name]').setValue(' next ')
    const before = reads()
    await submit(w)
    expect(sent('POST', '/branches')).toEqual([{ name: 'next', source_branch: 'main' }])
    expect(popup(w).exists()).toBe(false)
    expect(reads()).toBe(before + 1)
    expect(changes).toBe(1)
    expect(toast()).toBe('next 만듦')
  })

  it('starts a new branch from the branch itself in the right column, on its row and in its menu', async () => {
    const w = await openStation()
    const source = () => w.find<HTMLSelectElement>('[data-test=branch-source]').element.value
    await act(w, 'feat/topic', 'create')
    expect(source()).toBe('feat/topic')
    await press(w, '[data-test=popup-close]')
    await press(w, '[data-sha=t2] [data-op=create]')
    expect(source()).toBe('feat/topic')
    await menu(w, 'held')
    await press(w, '[data-popup=menu] [data-op=create]')
    expect(source()).toBe('held')
  })

  it('merges without a push unless it is asked for, and colors the rows of both branches meanwhile', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, status: 'merged' }))
    const w = await openStation()
    await act(w, 'feat/topic', 'merge')
    expect([w.find('[data-test=merge-branch]').text(), other(w).element.value, other(w).attributes('aria-label')]).toEqual(['feat/topic', 'main', '브랜치 선택'])
    expect(routes(w)).toEqual(['feat/topic → main', 'main → feat/topic'])
    expect(counts(w)).toEqual(['커밋 2개', '커밋 1개'])
    // No direction is chosen at first: nothing can be sent, and neither the push choice nor the colors are there.
    expect([checked(w), stopText(w), w.find('[data-test=merge-push]').exists(), colored(w)]).toEqual([[false, false], '방향을 고르세요', false, []])
    expect(w.find<HTMLButtonElement>('[data-test=popup-submit]').element.disabled).toBe(true)
    await submit(w)
    expect(sent('POST', '/branches/merge')).toEqual([])
    await way(w, 'out')
    expect(Object.fromEntries(colored(w))).toEqual({ t2: 'from', m2: 'into' })
    expect(w.find('[data-test=merge-backlog]').exists()).toBe(false)
    await submit(w)
    expect(toast()).toBe('feat/topic → main')
    expect(colored(w)).toEqual([])
    await act(w, 'feat/topic', 'merge')
    await way(w, 'out')
    await w.find('[data-test=merge-push]').setValue(true)
    expect(w.find('[data-test=merge-backlog]').text()).toContain('13')
    await submit(w)
    expect(toast()).toBe('feat/topic → main · 푸시 완료')
    const ends = { source_branch: 'feat/topic', target_branch: 'main' }
    expect(sent('POST', '/branches/merge')).toEqual([{ ...ends, push: false }, { ...ends, push: true }])
  })

  it('says why a merge cannot run, in the color of a warning, and does not send it', async () => {
    const w = await openStation({ base: { behind: 2 }, merges: [{ ...MERGE, source_branch: 'held', target_branch: 'odd' }] })
    const said = () => [w.find('[data-test=popup-stop]').text(), w.find<HTMLButtonElement>('[data-test=popup-submit]').element.disabled]
    await act(w, 'main', 'merge')
    // Opened on the base with several other branches: none is chosen, and there is no direction to ask for yet.
    expect([other(w).element.value, w.find('fieldset').exists(), ...said()]).toEqual(['', false, '브랜치를 고르세요', true])
    await other(w).setValue('feat/topic')
    expect(said()).toEqual(['방향을 고르세요', true])
    await way(w, 'in')
    expect(said()).toEqual(['베이스를 먼저 받아오세요', true])
    expect(w.find('[data-test=popup-stop]').classes()).not.toContain('is-error')
    await submit(w)
    await way(w, 'out')
    expect(said()).toEqual(['', false])
    await other(w).setValue('odd')
    expect(said()).toEqual(['이 브랜치는 합치기 진행 중', true])
    expect(sent('POST', '/branches/merge')).toEqual([])
    await menu(w, 'held')
    expect(w.find('[data-popup=menu] [data-op=merge] small').text()).toBe('합치기 진행 중')
  })

  it('merges into a base that is only behind, or has no remote to fetch from', async () => {
    const stop = (w: Wrapper) => w.find('[data-test=popup-stop]').text()
    const behind = await openStation({ base: { ahead: 0, behind: 2 } })
    await act(behind, 'feat/topic', 'merge')
    await way(behind, 'out')
    expect(stop(behind)).toBe('')
    behind.unmount()
    const local = await openStation({ base: { behind: 2 }, settings: config('') })
    await act(local, 'feat/topic', 'merge')
    await way(local, 'out')
    expect(stop(local)).toBe('')
  })

  it('merges either way, and picks the merge commit once the base has it', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, status: 'merged' }))
    const w = await openStation()
    await act(w, 'feat/topic', 'merge')
    await way(w, 'in')
    expect(Object.fromEntries(colored(w))).toEqual({ t2: 'into', m2: 'from' })
    await way(w, 'out')
    expect(Object.fromEntries(colored(w))).toEqual({ t2: 'from', m2: 'into' })
    apiFake.on('GET /api/v1/projects/:id/git/history', movedOn())
    await submit(w)
    expect(w.find('.graph-row.is-picked').attributes('data-sha')).toBe('m3')
  })

  it('has no push choice before the direction, and turns it off when the direction or the branch changes', async () => {
    const w = await openStation()
    const push = () => w.find<HTMLInputElement>('[data-test=merge-push]')
    await act(w, 'feat/topic', 'merge')
    expect(push().exists()).toBe(false)
    await way(w, 'out')
    expect([push().element.checked, w.find('.popup-check').text()]).toEqual([false, '합친 뒤 푸시'])
    await push().setValue(true)
    await way(w, 'in')
    expect(push().element.checked).toBe(false)
    await push().setValue(true)
    await other(w).setValue('held')
    expect([checked(w), push().exists()]).toEqual([[false, false], false])
    // The history has no tip of this branch: no number, and both ways can still be chosen.
    expect([counts(w), w.findAll<HTMLInputElement>('[data-way] input').map((input) => input.element.disabled)]).toEqual([[], [false, false]])
    await way(w, 'out')
    expect(push().element.checked).toBe(false)
  })

  it('turns a direction with nothing to bring off, and drops it when a new read finds it so', async () => {
    const w = await openStation()
    const topicAt = (tip: string) => apiFake.on('GET /api/v1/projects/:id/git/history', apiFake.ok(historyOf({
      refs: [{ name: 'main', kind: 'base', tip: 'm2', old: false }, { name: 'feat/topic', kind: 'local', tip, old: false }],
    })))
    await act(w, 'feat/topic', 'merge')
    await way(w, 'out')
    topicAt('m1')
    await press(w, '[data-test=graph-refresh]')
    await settle(3)
    expect([checked(w), stopText(w), colored(w)]).toEqual([[false, false], '방향을 고르세요', []])
    expect(w.find<HTMLInputElement>('[data-way=out] input').element.disabled).toBe(true)
    expect([w.find('[data-way=out] .popup-none').text(), counts(w)]).toEqual(['가져올 커밋이 없습니다', ['커밋 1개']])
    topicAt('m2')
    await press(w, '[data-test=graph-refresh]')
    await settle(3)
    expect(stopText(w)).toBe('가져올 커밋이 없습니다')
  })

  it('widens the window for long names only', async () => {
    const long = 'feature/2027-login-session-refresh'
    const w = await openStation({ branches: [...BRANCHES, branch(long, 'local')] })
    await act(w, 'feat/topic', 'merge')
    expect(popup(w).classes()).not.toContain('is-long')
    await other(w).setValue(long)
    expect(popup(w).classes()).toContain('is-long')
  })

  it('shows a merge that stopped on a conflict above the graph and gives it up after asking', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, ...MERGE, status: 'conflict', state: undefined }, 202))
    apiFake.on('POST /api/v1/projects/:id/git/merge/:merge/abort', apiFake.ok({ ok: true }))
    const w = await openStation()
    expect(w.find('[data-test=station-band]').exists()).toBe(false)
    await act(w, 'feat/topic', 'merge')
    await way(w, 'out')
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: BRANCHES, open_branch_merges: [MERGE] }))
    await submit(w)
    expect(w.find('[data-test=station-band]').text()).toContain('feat/topic → main')
    expect(w.find('[data-test=station-band] b').text()).toBe('합치기 충돌')
    expect(toast()).toBe('충돌')
    expect(w.find('[data-branch="feat/topic"] .branch-state').attributes('aria-label')).toBe('합치는 중')
    expect(w.find('[data-test=station-abort]').classes()).toEqual(['station-act'])
    await press(w, '[data-test=station-abort]')
    expect(w.find('[data-test=popup-submit]').classes()).toEqual(['is-sure'])
    expect(['[data-test=popup-head]', '.popup-body'].map((part) => popup(w).find(part).text())).toEqual(['그만두기', 'feat/topic → main그만두기'])
    expect(sent('POST', '/merge/31/abort')).toEqual([])
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: BRANCHES, open_branch_merges: [] }))
    await submit(w)
    expect(sent('POST', '/merge/31/abort')).toHaveLength(1)
    expect(w.find('[data-test=station-band]').exists()).toBe(false)
    expect(toast()).toBe('합치기 그만둠')
  })

  it('says how many files are in conflict when the server lists them', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, ...MERGE, status: 'conflict', state: undefined, remaining_conflicts: ['a.txt', 'b.txt'] }, 202))
    const w = await openStation()
    await act(w, 'feat/topic', 'merge')
    await way(w, 'out')
    await submit(w)
    expect(toast()).toBe('충돌 2개')
  })

  it('counts the conflicts that are left in the band', async () => {
    const w = await openStation({ merges: [{ ...MERGE, file_count: 3, resolved_count: 1 }] })
    expect(w.find('[data-test=station-band] b').text()).toBe('합치기 충돌 2')
  })

  it('has no band for a merge whose conflict is being resolved elsewhere', async () => {
    const w = await openStation({ merges: [{ ...MERGE, state: 'ai_resolving' }] })
    expect(w.find('[data-test=station-band]').exists()).toBe(false)
    expect(w.find('[data-test=station-abort]').exists()).toBe(false)
    expect(w.find('[data-branch="feat/topic"] .branch-state').attributes('aria-label')).toBe('합치는 중')
  })

  it('deletes after asking once more, and says the remote one stays', async () => {
    apiFake.on('DELETE /api/v1/projects/p/git/branches/feat/topic', apiFake.ok({ ok: true }))
    const w = await openStation()
    await press(w, '[data-branch="feat/topic"] .branch-pick')
    await press(w, '[data-test=detail-more]')
    await press(w, '[data-popup=menu] [data-op=delete]')
    expect(sent('DELETE', '/branches/feat/topic')).toHaveLength(0)
    expect(w.find('[data-test=popup-head]').text()).toBe('브랜치 지우기')
    expect(w.find('footer [data-test=popup-stop]').text()).toBe('원격에는 남습니다')
    expect(w.find('[data-test=popup-stop]').classes()).not.toContain('is-error')
    expect(w.find<HTMLButtonElement>('[data-test=popup-submit]').element.disabled).toBe(false)
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: BRANCHES.filter((row) => row.name !== 'feat/topic') }))
    await submit(w)
    expect(sent('DELETE', '/branches/feat/topic')).toHaveLength(1)
    expect(w.find('[data-test=station-detail]').text()).toContain('main')
    expect(toast()).toBe('feat/topic 지움')
  })

  it('turns delete off in the menu with the reason of the server, also one it does not know', async () => {
    const ahead = branch('ahead', 'local', { can_delete: false, delete_blocked_reason: 'branch_unmerged_commits', ahead_of_base: 7 })
    const w = await openStation({ branches: [...BRANCHES, ahead] })
    const reason = async (name: string) => {
      await menu(w, name)
      expect(w.find<HTMLButtonElement>('[data-popup=menu] [data-op=delete]').element.disabled).toBe(true)
      return w.find('[data-popup=menu] [data-op=delete] small').text()
    }
    expect(await reason('ahead')).toBe('병합 안 된 커밋 7개')
    expect(await reason('held')).toBe('병합 안 된 커밋 있음')
    expect(await reason('odd')).toBe('지울 수 없음')
  })

  it('has the menu of the base in the order of the design, with a line before what goes to origin', async () => {
    const w = await openStation()
    await menu(w, 'main')
    expect(ops(w, '[data-popup=menu]')).toEqual(['merge', 'create', 'fetch', 'push'])
    expect(w.findAll('[data-popup=menu] [role=menuitem]').map((row) => row.text())).toEqual(['합치기', '여기서 새 브랜치', 'main 받아오기', 'main 푸시'])
    expect(w.findAll('[data-popup=menu] > *').map((part) => part.element.tagName)).toEqual(['BUTTON', 'BUTTON', 'HR', 'BUTTON', 'BUTTON'])
    await press(w, '[data-popup=menu] [data-op=push]')
    expect(popup(w).attributes('data-popup')).toBe('push')
  })

  it('copies the number of a commit from its menu', async () => {
    const clipboard = clipboardFake()
    const w = await openStation()
    await w.find('[data-sha=m1]').trigger('contextmenu', { clientX: 40, clientY: 60 })
    expect(ops(w, '[data-popup=menu]')).toEqual(['copy'])
    await press(w, '[data-popup=menu] [data-op=copy]')
    await settle(3)
    expect(clipboard.writes).toEqual(['m1'])
    expect(popup(w).exists()).toBe(false)
    expect(toast()).toBe('m1 복사')
  })

  it('keeps what was picked while a branch was being imported or made', async () => {
    const [imported, made] = [apiFake.hold(), apiFake.hold()]
    apiFake.on('POST /api/v1/projects/:id/git/branches/import', imported.reply)
    apiFake.on('POST /api/v1/projects/:id/git/branches', made.reply)
    const w = await openStation()
    const picked = () => w.find('[data-test=station-detail] h3').text()
    const local = [...BRANCHES.filter((row) => row.name !== 'old'), branch('old', 'local')]
    await act(w, 'old', 'import')
    await press(w, '[data-branch="feat/topic"] .branch-pick')
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: local, open_branch_merges: [] }))
    imported.release(apiFake.ok({}))
    await settle(5)
    expect(w.find('[data-group=local] [data-branch=old]').exists()).toBe(true)
    expect(picked()).toBe('feat/topic')
    await press(w, '[data-test=station-new]')
    await w.find('[data-test=branch-name]').setValue('next')
    await submit(w)
    await press(w, '[data-branch=held] .branch-pick')
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: [...local, branch('next', 'local')], open_branch_merges: [] }))
    made.release(apiFake.ok({}))
    await settle(5)
    expect(w.find('[data-branch=next]').exists()).toBe(true)
    expect(picked()).toBe('held')
  })

  it('says that a number was copied on a row and in the right column, and leaves an open merge alone', async () => {
    const clipboard = clipboardFake()
    const w = await openStation()
    await act(w, 'feat/topic', 'merge')
    await press(w, '[data-sha=m1] [data-op=copy]')
    await settle(3)
    expect([toast(), popup(w).attributes('data-popup')]).toEqual(['m1 복사', 'merge'])
    await press(w, '[data-sha=m2] .graph-title')
    await press(w, '[data-test=station-detail] [data-op=copy]')
    await settle(3)
    expect([toast(), popup(w).attributes('data-popup')]).toEqual(['m2 복사', 'merge'])
    expect(w.find('[data-test=station-detail] [data-op=copy]').text()).toBe('번호 복사')
    expect(clipboard.writes).toEqual(['m1', 'm2'])
  })

  it.each([
    [409, 'git_checkout_missing', '저장소를 아직 가져오지 않았습니다.'],
    [409, 'invalid_state', '처리하지 못했습니다. 다시 시도해 주세요.'],
    [500, 'git_unavailable', '처리하지 못했습니다. 다시 시도해 주세요.'],
    [403, 'forbidden', '권한이 없습니다.'],
  ])('says why the branches and the history cannot be read: %i %s', async (status, code, text) => {
    const w = await openStation()
    const refused = apiFake.ok({ ok: false, error: { code } }, status)
    // Permissions of a second project are asked for with the whole list.
    apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
    apiFake.on('GET /api/v1/projects/other/git/branches', refused)
    apiFake.on('GET /api/v1/projects/other/git/history', refused)
    await w.setProps({ projectId: 'other' })
    await settle(5)
    expect(w.findAll('[role=alert]').map((alert) => alert.text())).toEqual([text, text])
  })

  it('closes only the small window on Escape', async () => {
    const w = await openStation({ real: true })
    const station = w.getComponent(GitStation)
    await station.get('[data-test=station-new]').trigger('click')
    await station.get('[data-test=branch-name]').trigger('keydown', { key: 'Escape' })
    expect(station.find('[data-test=station-popup]').exists()).toBe(false)
    expect(w.emitted('close')).toBeUndefined()
    await station.get('[data-test=station-new]').trigger('keydown', { key: 'Escape' })
    expect(w.emitted('close')).toHaveLength(1)
  })
})
