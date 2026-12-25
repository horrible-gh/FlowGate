import { beforeEach, describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { apiFake } from '@testkit/network/apiFake'
import { movedOn, openStation, press } from '@testkit/seed/features/git/stationScreen'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The bar of the Git station: the base's name in the room it has.
beforeEach(() => resetCapabilities())

/** The station on a base whose whole name takes 124px, and the name it shows in a room of that width. */
async function baseBox(branch: string) {
  const observer = resizeObserverFake()
  const w = await openStation({ base: { branch } })
  const box = w.find('[data-test=station-base]')
  const whole = box.find('.is-whole')
  elementSize(whole.element, { width: 124, height: 28 })
  const shown = () => box.find('.station-base-box:not(.is-whole)').text()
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
    expect(box.attributes('title')).toBe('feature/f1716')
  })

  it('measures the room and an unseen whole name, which do not change with what is shown', async () => {
    const { box, whole, observer, shownIn } = await baseBox('feature/f1716')
    expect(observer.observed()).toEqual(expect.arrayContaining([box.element, whole.element]))
    for (let i = 0; i < 3; i += 1) expect(await shownIn(100)).toBe('f1716')
    expect(whole.find('.station-base-text').attributes('data-text')).toBe('feature/f1716')
    expect(whole.attributes('aria-hidden')).toBe('true')
    expect(box.text()).toBe('f1716')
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
    const w = await openStation({ base: { branch: 'feature/v0.2.1', behind: 4 } })
    expect(w.findAll('.graph-sync > *').map((part) => part.text())).toEqual(['feature/v0.2.1', '받아오기4', '푸시13'])
  })
})
