import { defineComponent, h } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import MobileArchiveHost from '@/app/mobile/MobileArchiveHost.vue'
import { useMobileArchive, type MobileArchive } from '@/app/mobile/useMobileArchive'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { settle } from '@testkit/time/settle'

const group = { projectId: 'p', moduleName: 'ui', name: 'Design', archived: false }
const archivePath = 'POST /api/v1/projects/p/modules/ui/archive'
const restorePath = 'POST /api/v1/projects/p/modules/ui/restore'
const warning = () => document.querySelector('.ui-toast--warning .ui-toast-content')?.textContent?.trim()

async function mountArchive(locale: 'ko' | 'en' | 'ja' = 'ko') {
  signedIn()
  const onChange = vi.fn()
  let archive!: MobileArchive
  const host = defineComponent({
    setup() {
      archive = useMobileArchive({ onChange })
      return () => h(MobileArchiveHost, { archive })
    },
  })
  await mountApp(host, { locale })
  return { archive, onChange }
}

async function confirmArchive() {
  await settle()
  const buttons = document.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions button')
  expect(buttons).toHaveLength(2)
  buttons[1]!.click()
  await settle(3)
}

describe('mobile archive confirmation and feedback', () => {
  it.each([
    ['ko', 409, 'already_archived', '이미 아카이브된 그룹입니다.'],
    ['en', 409, 'already_archived', 'This group is already archived.'],
    ['ja', 409, 'already_archived', 'すでにアーカイブ済みのグループです。'],
    ['ko', 404, 'module_not_found', '그룹을 찾을 수 없습니다(이미 지워졌거나 옮겨졌습니다).'],
    ['en', 403, 'FORBIDDEN', 'Permission denied.'],
  ] as const)('explains a refused group archive in %s for %i %s without changing the tree', async (locale, status, code, message) => {
    const { archive, onChange } = await mountArchive(locale)
    const route = apiFake.on(archivePath, httpError(status, { ok: false, code, message: 'raw server detail' }))
    archive.archiveGroup(group)
    expect(route.requests).toHaveLength(0)
    await confirmArchive()
    expect(route.requests).toHaveLength(1)
    expect(warning()).toBe(message)
    expect(onChange).not.toHaveBeenCalled()
    expect(archive.groupItem(group).disabled).toBe(false)
  })

  it('cancels without writing and undoes a confirmed group archive without another prompt', async () => {
    const { archive, onChange } = await mountArchive()
    apiFake.on(archivePath, apiFake.ok({ ok: true, archived: true }))
    apiFake.on(restorePath, apiFake.ok({ ok: true, archived: false }))
    archive.archiveGroup(group)
    await settle()
    expect(document.querySelector('.ui-confirm-title')?.textContent).toBe('그룹 아카이브')
    document.querySelector<HTMLButtonElement>('.ui-confirm-actions button')!.click()
    await settle()
    expect(archive.confirmDialog.value).toBeNull()
    expect(apiFake.sequence()).not.toContain(archivePath)

    archive.archiveGroup(group)
    await confirmArchive()
    const undo = document.querySelector<HTMLButtonElement>('.ui-toast-action')
    expect(undo?.textContent).toBe('되돌리기')
    undo!.click()
    await settle(3)
    expect(apiFake.sequence().filter((call) => call.startsWith('POST '))).toEqual([archivePath, restorePath])
    expect(onChange.mock.calls).toEqual([true, false].map((archived) => [{ kind: 'group', projectId: 'p', id: 'ui', archived }]))
    expect(archive.confirmDialog.value).toBeNull()
    expect(document.querySelector('.ui-toast-action')).toBeNull()
  })

  it('checks the flow again at confirmation and refuses to archive it if a merge has started', async () => {
    const { archive, onChange } = await mountArchive()
    const reads = apiFake.on('GET /api/v1/flows/p.ui.0001/archive',
      apiFake.ok({ ok: true, archived: false, eligible: true, completed: false }),
      apiFake.ok({ ok: true, archived: false, eligible: false, reason: 'merge_session_open' }))
    await archive.archiveFlow({ projectId: 'p', flowId: 'p.ui.0001' })
    expect(reads.requests).toHaveLength(1)
    await confirmArchive()
    expect(reads.requests).toHaveLength(2)
    expect(warning()).toBe('열린 병합 세션이 있습니다.')
    expect(apiFake.requests.filter((request) => request.method === 'POST')).toHaveLength(0)
    expect(onChange).not.toHaveBeenCalled()
  })
})
