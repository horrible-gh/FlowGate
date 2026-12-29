import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import SelfcheckUnblockRow from '@/features/settings/components/SelfcheckUnblockRow.vue'
import type { RuntimeItem } from '@/features/settings/systemRuntimeApi'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

// The self-check line of the system AI run settings is one button whatever the number unblocked; the dialog lists the
// blocked names by group and a press unblocks or blocks a name (saved at once). Locked groups cannot be pressed. The
// dialog says first that a program not listed was never blocked. A refused save puts the list back as the server has it.

const GROUPS = [
  { id: 'shell', locked: true, names: ['bash', 'sh'] },
  { id: 'vcs', locked: false, names: ['git', 'gh', 'svn'] },
  { id: 'instant', locked: false, names: ['npx', 'uvx'] },
  { id: 'build', locked: false, names: ['make', 'just'] },
]
const item = (value: string): RuntimeItem => ({
  key: 'selfcheck_unblocked', kind: 'names', value, default: '', min: null, max: null, groups: GROUPS, fetch_and_run: ['npx', 'uvx'],
})

// What the server adds for execute mode: the names it alone refuses and the listed names it treats differently.
const EXECUTE: Partial<RuntimeItem> = {
  groups: [...GROUPS, { id: 'files', locked: false, names: ['rm', 'mv'] }],
  execute_groups: [{ id: 'execute_files', names: ['cp', 'tee'] }, { id: 'execute_run', names: ['dash', 'timeout'] }],
  execute_marks: { rm: 'always_blocked', mv: 'always_blocked', git: 'read_only', make: 'always_runs', npx: 'always_runs' },
}

const q = <T extends HTMLElement = HTMLElement>(selector: string) => document.body.querySelector<T>(selector)
const all = (selector: string) => [...document.body.querySelectorAll<HTMLElement>(selector)]
// The button's parts are spaced by CSS, so the spacing around the dot is made even here.
const summary = (wrapper: VueWrapper) => wrapper.get('[data-testid="unblock-open"]').text().replace(/\s*·\s*/g, ' · ')
const nameButton = (name: string) => q<HTMLButtonElement>(`[data-testid="unblock-dialog"] [data-name="${name}"]`)!

// Mounts the line as the screen does: a save answers with the stored value, which comes back as the item.
async function line(value = '', answer: (text: string) => boolean | Promise<boolean> = () => true, extra: Partial<RuntimeItem> = {}) {
  const saved: string[] = []
  let wrapper!: VueWrapper
  const mounted = await mountApp(SelfcheckUnblockRow, {
    props: {
      item: { ...item(value), ...extra }, label: '차단 풀기', hint: '기본 차단 목록 중 이 서버에서 풀 이름',
      save: async (text: string) => {
        saved.push(text)
        const ok = await answer(text)
        if (ok) await wrapper.setProps({ item: { ...item(text), ...extra } })
        return ok
      },
    },
  })
  wrapper = mounted.wrapper
  return { wrapper, saved }
}

async function openDialog(wrapper: VueWrapper) {
  await wrapper.get('[data-testid="unblock-open"]').trigger('click')
  await settle()
}

describe('SelfcheckUnblockRow', () => {
  it('the line is one button: nothing unblocked, then the count and the fetch-and-run count', async () => {
    const { wrapper } = await line()
    expect(summary(wrapper)).toBe('풀어 둔 것 없음 · 고르기 ▸')
    expect(wrapper.find('[data-testid="unblock-reset"]').exists()).toBe(false)
    expect(q('[data-testid="unblock-dialog"]')).toBeNull()
    await wrapper.setProps({ item: item('git,make,npx') })
    expect(summary(wrapper)).toBe('3개 풀어 둠 · 즉석 실행 1 · 고르기 ▸')
    expect(wrapper.findAll('.fgs-row')).toHaveLength(1)
  })

  it('the dialog says a program not listed was never blocked and lists every group', async () => {
    const { wrapper } = await line('git')
    await openDialog(wrapper)
    expect(q('[data-testid="unblock-not-listed"]')!.textContent).toBe('여기 없는 실행 파일은 등록하지 않아도 실행됩니다.')
    expect(q('[data-testid="unblock-view-all"]')!.textContent).toBe('전체 9')
    expect(q('[data-testid="unblock-view-open"]')!.textContent).toBe('풀어 둔 것 1')
    expect(all('[data-testid="unblock-dialog"] [data-group]').map(el => el.dataset.group)).toEqual(['shell', 'vcs', 'instant', 'build'])
    expect(q('[data-group="vcs"] strong')!.textContent).toBe('버전 관리')
    expect(nameButton('git').getAttribute('aria-pressed')).toBe('true')
    expect(nameButton('gh').getAttribute('aria-pressed')).toBe('false')
  })

  it('the close button and a refused save stay under the part that scrolls', async () => {
    const { wrapper } = await line('git')
    await openDialog(wrapper)
    await wrapper.setProps({ problem: 'refused' })
    const scrolls = q('[data-testid="unblock-dialog"]')!.parentElement!
    const close = q('[data-testid="unblock-close"]')!
    expect(scrolls.contains(q('[data-testid="unblock-search"]'))).toBe(true)
    expect(scrolls.contains(close)).toBe(false)
    expect(close.closest('[role="dialog"]')!.querySelector('[role="alert"]')!.textContent).toBe('refused')
    expect(scrolls.querySelector('[role="alert"]')).toBeNull()
    close.click()
    await settle()
    expect(q('[data-testid="unblock-dialog"]')).toBeNull()
  })

  it('a press unblocks a name and saves at once; a second press blocks it again', async () => {
    const { wrapper, saved } = await line('git')
    await openDialog(wrapper)
    nameButton('make').click()
    await settle()
    expect(saved).toEqual(['git,make'])
    expect(nameButton('make').classList.contains('on')).toBe(true)
    expect(wrapper.get('[data-testid="unblock-open"]').text()).toContain('2개 풀어 둠')
    nameButton('git').click()
    await settle()
    expect(saved).toEqual(['git,make', 'make'])
    expect(nameButton('git').getAttribute('aria-pressed')).toBe('false')
  })

  it('a locked name cannot be pressed and its group has no unblock-all button', async () => {
    const { wrapper, saved } = await line()
    await openDialog(wrapper)
    expect(nameButton('bash').disabled).toBe(true)
    expect(nameButton('bash').title).toBe('풀 수 없음')
    nameButton('bash').click()
    await settle()
    expect(saved).toEqual([])
    expect(q('[data-group="shell"] [data-testid="unblock-bulk"]')).toBeNull()
    expect(q('[data-group="shell"]')!.textContent).toContain('🔒')
  })

  it('the group button unblocks a whole group in one save, blocks it again, and the reset blocks everything', async () => {
    const { wrapper, saved } = await line('make')
    await openDialog(wrapper)
    const bulk = () => q<HTMLButtonElement>('[data-group="vcs"] [data-testid="unblock-bulk"]')!
    expect(bulk().textContent!.trim()).toBe('모두 풀기')
    bulk().click()
    await settle()
    expect(saved).toEqual(['gh,git,make,svn'])
    expect(bulk().textContent!.trim()).toBe('모두 막기')
    bulk().click()
    await settle()
    expect(saved[1]).toBe('make')
    await wrapper.get('[data-testid="unblock-reset"]').trigger('click')
    await settle()
    expect(saved[2]).toBe('')
    expect(summary(wrapper)).toBe('풀어 둔 것 없음 · 고르기 ▸')
  })

  it('an unblocked fetch-and-run name is marked, with the reason in its tooltip', async () => {
    const { wrapper } = await line('npx,make')
    await openDialog(wrapper)
    expect(nameButton('npx').classList.contains('fetch')).toBe(true)
    expect(nameButton('npx').title).toBe('풀면 인터넷에서 패키지를 받아 실행할 수 있습니다')
    // still blocked
    expect(nameButton('uvx').classList.contains('fetch')).toBe(false)
    expect(nameButton('make').classList.contains('fetch')).toBe(false)
    expect(wrapper.get('[data-testid="unblock-fetch"]').text()).toBe('· 즉석 실행 1')
  })

  it('the open view shows only the unblocked names and the search works in both views', async () => {
    const { wrapper } = await line('git,make')
    await openDialog(wrapper)
    q('[data-testid="unblock-view-open"]')!.click()
    await settle()
    expect(all('[data-testid="unblock-dialog"] [data-name]').map(el => el.dataset.name)).toEqual(['git', 'make'])
    const search = q<HTMLInputElement>('[data-testid="unblock-search"]')!
    search.value = 'ma'
    search.dispatchEvent(new Event('input'))
    await settle()
    expect(all('[data-testid="unblock-dialog"] [data-name]').map(el => el.dataset.name)).toEqual(['make'])
    q('[data-testid="unblock-view-all"]')!.click()
    search.value = 's'
    search.dispatchEvent(new Event('input'))
    await settle()
    expect(all('[data-testid="unblock-dialog"] [data-name]').map(el => el.dataset.name)).toEqual(['bash', 'sh', 'svn', 'just'])
    search.value = 'zzz'
    search.dispatchEvent(new Event('input'))
    await settle()
    expect(q('[data-testid="unblock-empty"]')!.textContent!.trim()).toBe('찾는 이름이 없습니다')
  })

  it('the dialog names the places the list applies to, and edit mode as the one it does not', async () => {
    const { wrapper } = await line()
    await openDialog(wrapper)
    const chips = all('[data-testid="unblock-scope"] .sur-chip')
    expect(chips.filter(el => el.classList.contains('on')).map(el => el.textContent)).toEqual(['✓ 셀프체크', '✓ 케이스 실행 명령', '✓ 채팅 실행 모드'])
    expect(chips.filter(el => !el.classList.contains('on')).map(el => el.textContent)).toEqual(['채팅 편집 모드 · 적용 안 됨'])
  })

  it('what execute mode treats differently is marked, once for a group that shares the mark', async () => {
    const { wrapper } = await line('', () => true, EXECUTE)
    await openDialog(wrapper)
    const groupMark = (id: string) => q(`[data-group="${id}"] [data-testid="unblock-group-mark"]`)?.textContent
    expect(groupMark('files')).toBe('실행 모드는 항상 막음')
    expect(nameButton('rm').textContent).toBe('rm')
    expect(groupMark('vcs')).toBeUndefined()
    expect(nameButton('git').textContent).toBe('git실행 모드는 조회만')
    expect(nameButton('make').textContent).toBe('make실행 모드는 항상 실행')
    expect(nameButton('npx').textContent).toBe('npx실행 모드는 항상 실행')
    expect(nameButton('gh').textContent).toBe('gh')
  })

  it('the names only execute mode refuses are two locked groups at the end, and unblocking all leaves them out', async () => {
    const { wrapper, saved } = await line('', () => true, EXECUTE)
    await openDialog(wrapper)
    expect(all('[data-testid="unblock-dialog"] [data-group]').map(el => el.dataset.group).slice(-2)).toEqual(['execute_files', 'execute_run'])
    expect(q('[data-testid="unblock-view-all"]')!.textContent).toBe('전체 15')
    for (const id of ['execute_files', 'execute_run']) {
      const group = q(`[data-group="${id}"]`)!
      expect(group.textContent).toContain('🔒')
      expect(group.querySelector('[data-testid="unblock-group-mark"]')!.textContent).toBe('실행 모드만')
      expect(group.querySelector('[data-testid="unblock-bulk"]')).toBeNull()
    }
    expect(nameButton('timeout').disabled).toBe(true)
    nameButton('timeout').click()
    await settle()
    expect(saved).toEqual([])
    q('[data-group="files"] [data-testid="unblock-bulk"]')!.click()
    await settle()
    expect(saved).toEqual(['mv,rm'])
  })

  it('a refused save puts the list back as the server has it', async () => {
    const { wrapper, saved } = await line('git', () => false)
    await openDialog(wrapper)
    nameButton('make').click()
    await settle()
    expect(saved).toEqual(['git,make'])
    expect(nameButton('make').classList.contains('on')).toBe(false)
    expect(wrapper.get('[data-testid="unblock-open"]').text()).toContain('1개 풀어 둠')
    await wrapper.setProps({ problem: 'bash: 풀 수 없는 이름입니다' })
    expect(wrapper.get('[data-testid="setting-problem"]').text()).toBe('bash: 풀 수 없는 이름입니다')
  })

  it('presses made while a save is out are sent together when it returns', async () => {
    let release: (ok: boolean) => void = () => {}
    let calls = 0
    const { wrapper, saved } = await line('', () => (++calls === 1 ? new Promise<boolean>(resolve => { release = resolve }) : true))
    await openDialog(wrapper)
    nameButton('git').click()
    await settle()
    nameButton('gh').click()
    nameButton('make').click()
    await settle()
    expect(saved).toEqual(['git'])
    release(true)
    await settle()
    expect(saved).toEqual(['git', 'gh,git,make'])
    expect(wrapper.get('[data-testid="unblock-open"]').text()).toContain('3개 풀어 둠')
  })
})
