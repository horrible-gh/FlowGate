/** flowgate.v02test.0119 (셀프체크 차단 풀기): System › AI run › Self-check has one more line. It is one button
 *  whatever the number unblocked; the dialog lists the 96 blocked names by group and a press unblocks / blocks a name
 *  (saved at once). Locked groups cannot be pressed. The dialog says first that a program not listed was never
 *  blocked. A refused save puts the list back as the server has it. */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import SelfcheckUnblockRow from '@/features/settings/components/SelfcheckUnblockRow.vue'
import type { RuntimeItem } from '@/features/settings/systemRuntimeApi'

registerAppMessages(i18n)

const GROUPS = [
  { id: 'shell', locked: true, names: ['bash', 'sh'] },
  { id: 'vcs', locked: false, names: ['git', 'gh', 'svn'] },
  { id: 'instant', locked: false, names: ['npx', 'uvx'] },
  { id: 'build', locked: false, names: ['make', 'just'] },
]
const item = (value: string): RuntimeItem => ({
  key: 'selfcheck_unblocked', kind: 'names', value, default: '', min: null, max: null, groups: GROUPS, fetch_and_run: ['npx', 'uvx'],
})

const mounted: VueWrapper<any>[] = []
const q = <T extends HTMLElement = HTMLElement>(selector: string) => document.body.querySelector<T>(selector)
const all = (selector: string) => [...document.body.querySelectorAll<HTMLElement>(selector)]
/** The button's words; its parts are spaced by CSS, so the spacing around "·" is made even here. */
const summary = (wrapper: VueWrapper<any>) => wrapper.get('[data-testid="unblock-open"]').text().replace(/\s*·\s*/g, ' · ')
const nameButton = (name: string) => q<HTMLButtonElement>(`[data-testid="unblock-dialog"] [data-name="${name}"]`)!

/** Mounts the line as the screen does: a save answers with the stored value, which comes back as the item. */
function line(value = '', answer: (text: string) => boolean | Promise<boolean> = () => true) {
  const saved: string[] = []
  const wrapper = mount(SelfcheckUnblockRow, {
    props: {
      item: item(value), label: '차단 풀기', hint: '기본 차단 목록 중 이 서버에서 풀 이름',
      save: async (text: string) => {
        saved.push(text)
        const ok = await answer(text)
        if (ok) await wrapper.setProps({ item: item(text) })
        return ok
      },
    },
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  return { wrapper, saved }
}
async function openDialog(wrapper: VueWrapper<any>) {
  await wrapper.get('[data-testid="unblock-open"]').trigger('click')
  await flushPromises()
}

beforeEach(() => { i18n.global.locale.value = 'ko' })
afterEach(() => {
  mounted.splice(0).reverse().forEach(w => w.unmount())
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('SelfcheckUnblockRow — 차단 풀기 (F119)', () => {
  it('the line is one button: nothing unblocked, then the count and the fetch-and-run count', async () => {
    const { wrapper } = line()
    expect(summary(wrapper)).toBe('풀어 둔 것 없음 · 고르기 ▸')
    expect(wrapper.find('[data-testid="unblock-reset"]').exists()).toBe(false)
    expect(q('[data-testid="unblock-dialog"]')).toBeNull()
    await wrapper.setProps({ item: item('git,make,npx') })
    expect(summary(wrapper)).toBe('3개 풀어 둠 · 즉석 실행 1 · 고르기 ▸')
    expect(wrapper.findAll('.fgs-row')).toHaveLength(1)
  })

  it('the dialog says a program not listed was never blocked and lists every group', async () => {
    const { wrapper } = line('git')
    await openDialog(wrapper)
    expect(q('[data-testid="unblock-not-listed"]')!.textContent).toBe('여기 없는 실행 파일은 원래 막혀 있지 않습니다. 등록하지 않아도 바로 실행됩니다.')
    expect(q('[data-testid="unblock-view-all"]')!.textContent).toBe('전체 9')
    expect(q('[data-testid="unblock-view-open"]')!.textContent).toBe('풀어 둔 것 1')
    expect(all('[data-testid="unblock-dialog"] [data-group]').map(el => el.dataset.group)).toEqual(['shell', 'vcs', 'instant', 'build'])
    expect(q('[data-group="vcs"] strong')!.textContent).toBe('버전 관리')
    expect(nameButton('git').getAttribute('aria-pressed')).toBe('true')
    expect(nameButton('gh').getAttribute('aria-pressed')).toBe('false')
  })

  it('a press unblocks a name and saves at once; a second press blocks it again', async () => {
    const { wrapper, saved } = line('git')
    await openDialog(wrapper)
    nameButton('make').click()
    await flushPromises()
    expect(saved).toEqual(['git,make'])
    expect(nameButton('make').classList.contains('on')).toBe(true)
    expect(wrapper.get('[data-testid="unblock-open"]').text()).toContain('2개 풀어 둠')
    nameButton('git').click()
    await flushPromises()
    expect(saved).toEqual(['git,make', 'make'])
    expect(nameButton('git').getAttribute('aria-pressed')).toBe('false')
  })

  it('a locked name cannot be pressed and its group has no [모두 풀기]', async () => {
    const { wrapper, saved } = line()
    await openDialog(wrapper)
    expect(nameButton('bash').disabled).toBe(true)
    expect(nameButton('bash').title).toBe('풀 수 없음')
    nameButton('bash').click()
    await flushPromises()
    expect(saved).toEqual([])
    expect(q('[data-group="shell"] [data-testid="unblock-bulk"]')).toBeNull()
    expect(q('[data-group="shell"]')!.textContent).toContain('🔒')
  })

  it('[모두 풀기] unblocks a whole group in one save, [모두 막기] blocks it; ↺ blocks everything again', async () => {
    const { wrapper, saved } = line('make')
    await openDialog(wrapper)
    const bulk = () => q<HTMLButtonElement>('[data-group="vcs"] [data-testid="unblock-bulk"]')!
    expect(bulk().textContent!.trim()).toBe('모두 풀기')
    bulk().click()
    await flushPromises()
    expect(saved).toEqual(['gh,git,make,svn'])
    expect(bulk().textContent!.trim()).toBe('모두 막기')
    bulk().click()
    await flushPromises()
    expect(saved[1]).toBe('make')
    await wrapper.get('[data-testid="unblock-reset"]').trigger('click')
    await flushPromises()
    expect(saved[2]).toBe('')
    expect(summary(wrapper)).toBe('풀어 둔 것 없음 · 고르기 ▸')
  })

  it('an unblocked fetch-and-run name is marked, with the reason in its tooltip', async () => {
    const { wrapper } = line('npx,make')
    await openDialog(wrapper)
    expect(nameButton('npx').classList.contains('fetch')).toBe(true)
    expect(nameButton('npx').title).toBe('풀면 인터넷에서 패키지를 받아 실행할 수 있습니다')
    expect(nameButton('uvx').classList.contains('fetch')).toBe(false)    // still blocked
    expect(nameButton('make').classList.contains('fetch')).toBe(false)
    expect(wrapper.get('[data-testid="unblock-fetch"]').text()).toBe('· 즉석 실행 1')
  })

  it('[풀어 둔 것] shows only the unblocked names; the search works in both views', async () => {
    const { wrapper } = line('git,make')
    await openDialog(wrapper)
    q('[data-testid="unblock-view-open"]')!.click()
    await flushPromises()
    expect(all('[data-testid="unblock-dialog"] [data-name]').map(el => el.dataset.name)).toEqual(['git', 'make'])
    const search = q<HTMLInputElement>('[data-testid="unblock-search"]')!
    search.value = 'ma'
    search.dispatchEvent(new Event('input'))
    await flushPromises()
    expect(all('[data-testid="unblock-dialog"] [data-name]').map(el => el.dataset.name)).toEqual(['make'])
    q('[data-testid="unblock-view-all"]')!.click()
    search.value = 's'
    search.dispatchEvent(new Event('input'))
    await flushPromises()
    expect(all('[data-testid="unblock-dialog"] [data-name]').map(el => el.dataset.name)).toEqual(['bash', 'sh', 'svn', 'just'])
    search.value = 'zzz'
    search.dispatchEvent(new Event('input'))
    await flushPromises()
    expect(q('[data-testid="unblock-empty"]')!.textContent!.trim()).toBe('찾는 이름이 없습니다')
  })

  it('a refused save puts the list back as the server has it', async () => {
    const { wrapper, saved } = line('git', () => false)
    await openDialog(wrapper)
    nameButton('make').click()
    await flushPromises()
    expect(saved).toEqual(['git,make'])
    expect(nameButton('make').classList.contains('on')).toBe(false)
    expect(wrapper.get('[data-testid="unblock-open"]').text()).toContain('1개 풀어 둠')
    await wrapper.setProps({ problem: 'bash: 풀 수 없는 이름입니다' })
    expect(wrapper.get('[data-testid="setting-problem"]').text()).toBe('bash: 풀 수 없는 이름입니다')
  })

  it('presses made while a save is out are sent together when it returns', async () => {
    let release: (ok: boolean) => void = () => {}
    let calls = 0
    const { wrapper, saved } = line('', () => (++calls === 1 ? new Promise<boolean>(resolve => { release = resolve }) : true))
    await openDialog(wrapper)
    nameButton('git').click()
    await flushPromises()
    nameButton('gh').click()
    nameButton('make').click()
    await flushPromises()
    expect(saved).toEqual(['git'])
    release(true)
    await flushPromises()
    expect(saved).toEqual(['git', 'gh,git,make'])
    expect(wrapper.get('[data-testid="unblock-open"]').text()).toContain('3개 풀어 둠')
  })
})
