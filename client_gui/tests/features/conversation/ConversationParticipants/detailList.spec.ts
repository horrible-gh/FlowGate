import { describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { mountStrip, people, type MountedStrip } from '@testkit/seed/features/conversation/participantsStrip'

const visible = (strip: MountedStrip) => strip.wrapper.findAll('[data-test="conv-participant"]').filter((chip) => chip.isVisible())
const more = (strip: MountedStrip) => strip.wrapper.find('[data-test="conv-participants-more"]')
const entries = (strip: MountedStrip) => strip.wrapper.findAll('[data-test="conv-participant-detail"]')

describe('participant strip detail list', () => {
  it('keeps an open list current for name, kind and count changes', async () => {
    const strip = await mountStrip(9, { width: 240, chip: 60 })
    await more(strip).trigger('click')
    const updated = people(15)
    updated[0] = { key: 'actual:user-key', displayName: '실제 표시명', kind: 'reviewer', lastReadSeq: 12345 }
    await strip.wrapper.setProps({ participants: updated })
    await strip.fit()
    expect(entries(strip)).toHaveLength(15)
    expect(entries(strip)[0].text()).toContain('실제 표시명')
    expect(entries(strip)[0].text()).toContain('reviewer')
    expect(entries(strip)[0].text()).not.toContain('actual:user-key')
    expect(entries(strip)[0].text()).not.toContain('12345')
    expect(entries(strip)[0].attributes('title')).toBe('실제 표시명 · reviewer · actual:user-key')
    expect(entries(strip)[0].attributes('data-last-read-seq')).toBe('12345')
    expect(more(strip).text()).toBe('+12')

    await strip.wrapper.setProps({ participants: people(1) })
    await strip.fit()
    expect(entries(strip)).toHaveLength(1)
    expect(more(strip).exists()).toBe(false)

    await strip.wrapper.setProps({ participants: [] })
    expect(strip.wrapper.find('[data-test="conv-participants"]').exists()).toBe(false)

    await strip.wrapper.setProps({ participants: people(9) })
    await strip.fit()
    expect(more(strip).text()).toBe('+6')
    expect(entries(strip)).toHaveLength(0)
  })

  it('lists only name and kind per entry, with no read position, keeping the other details in the tooltip', async () => {
    const strip = await mountStrip(15, { width: 240, chip: 60 })
    await more(strip).trigger('click')
    const list = strip.wrapper.get('[data-test="conv-participants-list"]')
    expect(list.text()).not.toMatch(/#\d|읽음|ai:fixture/)
    expect(entries(strip)).toHaveLength(15)
    entries(strip).forEach((item, i) => {
      const person = people(15)[i]
      const kind = i === 0 ? '사용자' : 'AI'
      expect(item.find('.conv-people-name').text()).toBe(person.displayName)
      expect(item.find('.conv-people-kind').text()).toBe(kind)
      expect(item.text().split(person.displayName as string)).toHaveLength(2)
      expect(item.attributes('title')).toBe(`${person.displayName} · ${kind} · ${person.key}`)
      expect(item.attributes('data-last-read-seq')).toBe(String(person.lastReadSeq))
    })
  })

  it('shows chips by name only, without the read position, and focuses the detail of a clicked chip', async () => {
    const strip = await mountStrip(3, { width: 240, chip: 60 })
    const chip = visible(strip)[1]
    expect(chip.attributes('title')).toBe('Model 1 · AI · ai:fixture-1')
    expect(chip.attributes('aria-label')).toBe('Model 1 · AI · ai:fixture-1')
    expect(chip.attributes('data-last-read-seq')).toBe('11')
    expect(visible(strip).map((c) => c.text().replace(/\s+/g, ''))).toEqual(['●Model0', '◆Model1', '◆Model2'])
    expect(strip.wrapper.find('[data-test="conv-participants"]').text()).not.toMatch(/#\d/)

    await chip.trigger('click')
    expect(document.activeElement).toBe(entries(strip)[1].element)
    await entries(strip)[1].trigger('keydown', { key: 'Escape' })
    expect(entries(strip)).toHaveLength(0)
    expect(document.activeElement).toBe(chip.element)
  })

  it('supports keyboard navigation, Escape, an outside click and focus leaving the strip', async () => {
    const strip = await mountStrip(15, { width: 240, chip: 60 })
    const trigger = more(strip)
    ;(trigger.element as HTMLElement).focus()
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement).toBe(entries(strip)[0].element)
    await entries(strip)[0].trigger('keydown', { key: 'End' })
    expect(document.activeElement).toBe(entries(strip)[14].element)
    await entries(strip)[14].trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement).toBe(entries(strip)[0].element)
    await entries(strip)[0].trigger('keydown', { key: 'Escape' })
    expect(document.activeElement).toBe(trigger.element)
    expect(trigger.attributes('aria-expanded')).toBe('false')

    await trigger.trigger('click')
    expect(entries(strip)).toHaveLength(15)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await settle()
    expect(entries(strip)).toHaveLength(0)

    await trigger.trigger('click')
    expect(entries(strip)).toHaveLength(15)
    const outside = document.createElement('button')
    document.body.append(outside)
    outside.focus()
    await settle()
    expect(entries(strip)).toHaveLength(0)
  })
})
