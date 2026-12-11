import { describe, expect, it } from 'vitest'
import { mountStrip, people, type MountedStrip } from '@testkit/seed/features/conversation/participantsStrip'

const visible = (strip: MountedStrip) => strip.wrapper.findAll('[data-test="conv-participant"]').filter((chip) => chip.isVisible())
const more = (strip: MountedStrip) => strip.wrapper.find('[data-test="conv-participants-more"]')
const entries = (strip: MountedStrip) => strip.wrapper.findAll('[data-test="conv-participant-detail"]')

describe('participant strip overflow', () => {
  it.each([
    [1, 90, 1], [3, 90, 0], [9, 90, 0], [15, 90, 0],
    [1, 240, 1], [3, 240, 3], [9, 240, 3], [15, 240, 3],
    [1, 800, 1], [3, 800, 3], [9, 800, 9], [15, 800, 11],
  ])('%i participants in %i px show %i complete chips', async (count, available, shown) => {
    const strip = await mountStrip(count, { width: available, chip: 60 })
    expect(visible(strip)).toHaveLength(shown)
    if (shown === count) {
      expect(more(strip).exists()).toBe(false)
    } else {
      expect(more(strip).text()).toBe(`+${count - shown}`)
      expect(more(strip).attributes('aria-label')).toBe(`전체 참여자 ${count}명 보기`)
      await more(strip).trigger('click')
      expect(entries(strip)).toHaveLength(count)
      expect(entries(strip).map((item) => item.attributes('data-participant-key'))).toEqual(people(count).map((p) => p.key))
    }
  })

  it('reflows when the width or the intrinsic chip size changes, including a hidden panel that is shown again', async () => {
    const strip = await mountStrip(9, { width: 240, chip: 60 })
    expect(visible(strip)).toHaveLength(3)

    strip.layout.width = 800
    await strip.fit()
    expect(visible(strip)).toHaveLength(9)

    strip.layout.chip = 300
    await strip.fit()
    expect(visible(strip)).toHaveLength(2)

    // A hidden panel measures as zero wide; coming back at a narrow width folds every chip.
    strip.layout.width = 0
    await strip.fit()
    strip.layout.width = 90
    await strip.fit()
    expect(visible(strip)).toHaveLength(0)
    expect(more(strip).text()).toBe('+9')
  })

  it('returns focus to the overflow button when the focused chip folds, and stops observing when unmounted', async () => {
    const strip = await mountStrip(3, { width: 240, chip: 60 })
    ;(visible(strip)[2].element as HTMLElement).focus()

    strip.layout.width = 90
    await strip.fit()
    expect(document.activeElement).toBe(more(strip).element)

    strip.layout.width = 800
    await strip.fit()
    expect(document.activeElement).toBe(visible(strip)[0].element)

    expect(strip.observers.observed().length).toBeGreaterThan(0)
    strip.wrapper.unmount()
    expect(strip.observers.observed()).toEqual([])
  })
})
