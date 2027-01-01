import { beforeEach, describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { apiFake } from '@testkit/network/apiFake'
import { movedOn, openStation, press } from '@testkit/seed/features/git/stationScreen'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The bar of the Git station: the base's name in the room it has, and the project's base on fetch and push.
beforeEach(() => resetCapabilities())

/** The station on a base whose whole name takes 124px, and the name it shows in a room of that width. */
async function baseBox(branch: string) {
  const observer = resizeObserverFake()
  const w = await openStation({ base: { branch } })
  const box = w.find('[data-test=station-base]')
  const whole = box.find('.is-whole')
  elementSize(whole.element, { width: 124, height: 28 })
  const shown = () => box.find('button .station-base-text').text()
  const shownIn = async (width: number) => {
    elementSize(box.element, { width, height: 28 })
    observer.resize(box.element, { width, height: 28 })
    await settle()
    return shown()
  }
  return { w, box, whole, observer, shown, shownIn }
}

describe('Git station bar', () => {
  it('leaves the folders of the base out while the whole name has no room, and shows them again', async () => {
    const { box, shownIn } = await baseBox('feature/f1716')
    expect(await shownIn(124)).toBe('feature/f1716')
    expect(await shownIn(111.6)).toBe('f1716')
    expect(await shownIn(76)).toBe('f1716')
    expect(await shownIn(124)).toBe('feature/f1716')
    expect(box.find('button').attributes('title')).toBe('기준 브랜치 · feature/f1716')
  })

  it('measures the room and an unseen whole name, which do not change with what is shown', async () => {
    const { box, whole, observer, shownIn } = await baseBox('feature/f1716')
    expect(observer.observed()).toEqual(expect.arrayContaining([box.element, whole.element]))
    for (let i = 0; i < 3; i += 1) expect(await shownIn(100)).toBe('f1716')
    expect(whole.find('.station-base-text').attributes('data-text')).toBe('feature/f1716')
    expect(whole.attributes('aria-hidden')).toBe('true')
    expect(box.find('button').text()).toBe('기준f1716▾')
  })

  it('goes on with the name of another base, whole when it has no folder', async () => {
    const { w, whole, shown, shownIn } = await baseBox('feature/f1716')
    await shownIn(100)
    apiFake.on('GET /api/v1/projects/:id/git/history', movedOn())
    await press(w, '[data-test=graph-refresh]')
    await settle(3)
    expect(whole.find('.station-base-text').attributes('data-text')).toBe('main')
    expect(shown()).toBe('main')
  })

  it('stands before fetch and push with their numbers', async () => {
    const w = await openStation({ base: { branch: 'main', behind: 1834 } })
    expect(w.findAll('.graph-sync button').map((part) => part.text())).toEqual(['기준main▾', 'main받아오기1834', 'main푸시13'])
    expect(w.find('[data-test=station-fetch] .station-act-name').text()).toBe('main')
  })

  it.each([
    ['ko', ['main 받아오기', 'main 푸시'], ['main 받아오기 4', 'main 푸시']],
    ['en', ['main Fetch', 'main Push'], ['main Fetch 4', 'main Push']],
    ['ja', ['main 取得', 'main プッシュ'], ['main 取得 4', 'main プッシュ']],
  ] as const)('says what fetch and push do to which branch, or what is in the way (%s)', async (locale, titles, names) => {
    const buttons = ['fetch', 'push'].map((op) => `[data-test=station-${op}]`)
    const w = await openStation({ base: { ahead: 0, behind: 0 }, locale })
    expect(buttons.map((button) => w.find(button).attributes('title'))).toEqual(titles)
    w.unmount()
    const behind = await openStation({ base: { ahead: 0, behind: 4 }, locale })
    expect(buttons.map((button) => behind.find(button).attributes('aria-label'))).toEqual(names)
    expect(behind.find(buttons[1]).attributes('title')).toBe({ ko: '먼저 받아오기', en: 'Fetch first', ja: '先に取得' }[locale])
  })
})
