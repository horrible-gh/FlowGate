import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { serveGeneral, type GeneralServer } from '@testkit/seed/features/settings/views/generalServer'
import { beginSession, click, endSession, expectNoForeignWrites, mounted, open, patches } from '@testkit/seed/features/settings/views/systemSession'
import { settle } from '@testkit/time/settle'

// System › General: how a test evidence image is stored (test_image_format), one auto-saving list.

const GENERAL = '/settings/system/general'
const LINE = '[data-setting="test_image_format"]'
const LIST = `${LINE} [data-testid="setting-input"]`
const RESET = `${LINE} [data-testid="setting-reset"]`
const PROBLEM = `${LINE} [data-testid="setting-problem"]`

let server: GeneralServer

beforeEach(async () => {
  await beginSession()
  server = serveGeneral()
})
afterEach(() => {
  endSession()
  expectNoForeignWrites()
})

const shown = () => (mounted().get(LIST).element as HTMLSelectElement).value

async function choose(value: string) {
  await mounted().get(LIST).setValue(value)
  await settle(5)
}

describe('test image format', () => {
  it('lists the four formats below the upload limit with the default chosen and no reset button', async () => {
    const w = await open(GENERAL)
    const card = w.get('[data-card="test-image"]')
    expect(card.get('h3').text()).toBe('테스트 이미지')
    expect(card.get('label').text()).toBe('저장 방식')
    expect(card.findAll('option').map((option) => option.text())).toEqual(['PNG 256색 + WebP', '무손실 WebP', 'PNG 256색', '원본 그대로'])
    expect(card.findAll('small').length).toBe(0)
    expect(shown()).toBe('png256_webp')
    expect(w.find(RESET).exists()).toBe(false)
    const cards = w.findAll('[data-card]').map((section) => section.attributes('data-card'))
    expect(cards[cards.indexOf('attach-upload') + 1]).toBe('test-image')
  })

  it('saves a choice at once and alone; the reset button goes back to the default', async () => {
    const w = await open(GENERAL)
    await choose('webp')
    expect(patches()).toEqual([{ updates: { test_image_format: 'webp' } }])
    expect(server.stored('test_image_format')).toBe('webp')
    expect(w.get('[data-testid="autosave"]').classes()).toContain('saved')
    expect(w.get(RESET).attributes('title')).toContain('PNG 256색 + WebP')
    await click(w, RESET)
    expect(server.stored('test_image_format')).toBe('png256_webp')
    expect(shown()).toBe('png256_webp')
    expect(w.find(RESET).exists()).toBe(false)
  })

  it('a save that is not confirmed is an error on the line and the list shows the stored value', async () => {
    server.storeOther = { test_image_format: 'original' }
    const w = await open(GENERAL)
    await choose('png256')
    expect(w.find(PROBLEM).exists()).toBe(true)
    expect(w.get('[data-testid="autosave"]').classes()).toContain('error')
    expect(shown()).toBe('original')
  })

  it('a server without the row keeps the other lines working and only this card says so', async () => {
    delete server.rows.test_image_format
    const w = await open(GENERAL)
    expect(w.find('[data-testid="test-image-missing"]').exists()).toBe(true)
    expect(w.find(LIST).exists()).toBe(false)
    expect(w.find('[data-setting="attach_upload_max_mb"] [data-testid="setting-input"]').exists()).toBe(true)
  })

  it('has its texts in every locale', () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const key of ['title', 'label', 'formats.png256_webp', 'formats.webp', 'formats.png256', 'formats.original']) {
        expect(i18n.global.te(`gui.settings.general.test_image.${key}`, locale)).toBe(true)
      }
    }
  })
})
