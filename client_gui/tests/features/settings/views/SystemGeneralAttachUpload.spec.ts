import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { serveGeneral, type GeneralServer } from '@testkit/seed/features/settings/views/generalServer'
import {
  beginSession, calls, click, endSession, expectNoForeignWrites, mounted, open, patches, type as typeInto, unloadHeld, writes,
} from '@testkit/seed/features/settings/views/systemSession'
import { settle } from '@testkit/time/settle'

const GENERAL = '/settings/system/general'
const UPLOAD = '[data-testid="attach-upload-value"]'
const UPLOAD_SAVE = '[data-testid="attach-upload-save"]'

let server: GeneralServer

beforeEach(async () => {
  await beginSession()
  server = serveGeneral()
})
afterEach(() => {
  endSession()
  expectNoForeignWrites()
})

const uploadField = () => mounted().get(UPLOAD).element as HTMLInputElement

describe('attachment upload limit', () => {
  it('shows the stored MB, saves attach_upload_max_mb alone, the re-read agrees and Saved shows', async () => {
    const w = await open(GENERAL)
    const card = w.get('[data-card="attach-upload"]')
    expect(card.get('h3').text()).toBe('첨부 올리기 한도')
    expect(card.get('label').text()).toBe('파일당 최대 크기 (MB)')
    // no explanation, range or default
    expect(card.findAll('small').length).toBe(0)
    expect(uploadField().value).toBe('20')
    expect(w.get(UPLOAD_SAVE).attributes('disabled')).toBeDefined()
    await typeInto(w, UPLOAD, '8')
    await click(w, UPLOAD_SAVE)
    expect(patches()).toEqual([{ updates: { attach_upload_max_mb: '8' } }])
    expect(calls().slice(-2)).toEqual(['PATCH /api/v1/system/settings', 'GET /api/v1/system/settings'])
    expect(server.stored('attach_upload_max_mb')).toBe('8')
    expect(w.find('[data-testid="attach-upload-saved"]').exists()).toBe(true)
    expect(w.find('[data-testid="attach-upload-error"]').exists()).toBe(false)
  })

  it.each([
    ['999', '100'], ['101', '100'], ['100', '100'], ['0', '1'], ['abc', '1'], ['-1', '1'], ['2.5', '1'], ['', '1'], [' 7 ', '7'],
    // A number over 100 is a number first: it becomes 100, never 1 — the stored value stays a whole number.
    ['100.5', '100'], ['100.0001', '100'], ['1000.25', '100'], ['100.0', '100'], ['-0.5', '1'],
  ])('%j becomes %j when the field is left — no range message, nothing sent until Save', async (typed, fixed) => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, typed)
    await w.get(UPLOAD).trigger('blur')
    await settle(3)
    expect(uploadField().value).toBe(fixed)
    expect(w.get('[data-card="attach-upload"]').find('.fgs-error').exists()).toBe(false)
    expect(w.get('[data-card="attach-upload"]').text()).not.toMatch(/1~100|1~64/)
    expect(patches()).toEqual([])
    await click(w, UPLOAD_SAVE)
    expect(patches()).toEqual([{ updates: { attach_upload_max_mb: fixed } }])
    expect(server.stored('attach_upload_max_mb')).toBe(fixed)
    expect(uploadField().value).toBe(fixed)
  })

  it('Enter corrects the field without sending; Save corrects before sending (999 → 100, 0 → 1)', async () => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '999')
    await w.get(UPLOAD).trigger('keydown', { key: 'Enter' })
    await settle(3)
    expect(uploadField().value).toBe('100')
    expect(patches()).toEqual([])

    await typeInto(w, UPLOAD, '0')
    // no blur in between
    await click(w, UPLOAD_SAVE)
    expect(patches()).toEqual([{ updates: { attach_upload_max_mb: '1' } }])
    expect(uploadField().value).toBe('1')
    expect(server.stored('attach_upload_max_mb')).toBe('1')
  })

  it('Save corrects 100.5 to 100 before sending (no blur, no Enter)', async () => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '100.5')
    await click(w, UPLOAD_SAVE)
    expect(patches()).toEqual([{ updates: { attach_upload_max_mb: '100' } }])
    expect(uploadField().value).toBe('100')
    expect(server.stored('attach_upload_max_mb')).toBe('100')
  })

  it('a value that corrects to the stored one sends nothing ("020" is 20)', async () => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '020')
    await click(w, UPLOAD_SAVE)
    expect(patches()).toEqual([])
    expect(uploadField().value).toBe('20')
    expect(unloadHeld()).toBe(false)
  })

  it('the server answer fills the field again (its own correction wins)', async () => {
    server.answerOther = { attach_upload_max_mb: '30' }
    server.storeOther = { attach_upload_max_mb: '30' }
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '40')
    await click(w, UPLOAD_SAVE)
    expect(patches()).toEqual([{ updates: { attach_upload_max_mb: '40' } }])
    expect(uploadField().value).toBe('30')
    expect(w.find('[data-testid="attach-upload-saved"]').exists()).toBe(true)
    expect(w.find('[data-testid="attach-upload-error"]').exists()).toBe(false)
  })

  it('an answer without `updated` is not a completed save: error, re-read, input kept', async () => {
    server.dropUpdated = true
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '50')
    await click(w, UPLOAD_SAVE)
    expect(w.get('[data-testid="attach-upload-error"]').text()).toContain('저장 결과를 확인하지 못했습니다')
    expect(w.find('[data-testid="attach-upload-saved"]').exists()).toBe(false)
    expect(calls().slice(-2)).toEqual(['PATCH /api/v1/system/settings', 'GET /api/v1/system/settings'])
  })

  it('a server without the row keeps the other editors working and only this card says so', async () => {
    delete server.rows.attach_upload_max_mb
    const w = await open(GENERAL)
    expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
    expect(w.find('[data-testid="attach-upload-missing"]').exists()).toBe(true)
    expect(w.find(UPLOAD).exists()).toBe(false)
    expect(w.find('[data-testid="scratch-value"]').exists()).toBe(true)
  })

  it('the old attachment read limit is gone: no card, text or message key (ko / en / ja)', async () => {
    const w = await open(GENERAL)
    expect(w.find('[data-card="attach-read"]').exists()).toBe(false)
    expect(w.find('[data-testid^="attach-read-"]').exists()).toBe(false)
    expect(w.text()).not.toContain('AI 첨부 읽기 상한')
    for (const locale of ['ko', 'en', 'ja'] as const) {
      expect(i18n.global.te('gui.settings.general.attach_read.title', locale)).toBe(false)
      expect(i18n.global.te('gui.settings.general.attach_upload.title', locale)).toBe(true)
    }
  })
})

describe('the saved notice belongs to the saved value', () => {
  it('Scratch: saved 6 hour, then typing 8 (or another unit) takes the notice away; the server keeps 6 hour', async () => {
    const w = await open(GENERAL)
    await typeInto(w, '[data-testid="scratch-value"]', '6')
    await w.get('[data-testid="scratch-unit"]').setValue('hour')
    await click(w, '[data-testid="scratch-save"]')
    expect(w.find('[data-testid="scratch-saved"]').exists()).toBe(true)
    await typeInto(w, '[data-testid="scratch-value"]', '8')
    expect(w.find('[data-testid="scratch-saved"]').exists()).toBe(false)
    // 8 hour is unsaved
    expect(w.get('[data-testid="scratch-save"]').attributes('disabled')).toBeUndefined()
    await typeInto(w, '[data-testid="scratch-value"]', '6')
    await w.get('[data-testid="scratch-unit"]').setValue('day')
    await settle(3)
    expect(w.find('[data-testid="scratch-saved"]').exists()).toBe(false)
    expect(patches()).toEqual([{ updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'hour' } }])
    expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['6', 'hour'])
  })

  it('attachment upload limit: saved 5, then typing 8 takes the notice away; the server keeps 5', async () => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '5')
    await click(w, UPLOAD_SAVE)
    expect(w.find('[data-testid="attach-upload-saved"]').exists()).toBe(true)
    await typeInto(w, UPLOAD, '8')
    expect(w.find('[data-testid="attach-upload-saved"]').exists()).toBe(false)
    expect(patches()).toEqual([{ updates: { attach_upload_max_mb: '5' } }])
    expect(server.stored('attach_upload_max_mb')).toBe('5')
  })
})

describe('the general screen carries no explanatory text, range or default', () => {
  it('no page description, Root note, source line or Scratch hint; the environment notice stays', async () => {
    const w = await open(GENERAL)
    expect(w.find('.fgs-ptitle p').exists()).toBe(false)
    expect(w.get('.fgs-ptitle h2').text()).toBe('일반')
    expect(w.get('[data-card="scratch"]').findAll('small').length).toBe(0)
    expect(w.text()).not.toContain('기본값은 7일')
    expect(w.get('[data-testid="root-env-override"]').text()).toContain('FLOWGATE_STORAGE_DIR')
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const key of ['gui.settings.page_sub.system_general', 'gui.settings.general.root.readonly_hint', 'gui.settings.general.root.source',
        'gui.settings.general.root.sources.env', 'gui.settings.general.scratch.hint', 'gui.attachment_request.settings.system_hint']) {
        expect(i18n.global.te(key, locale)).toBe(false)
      }
    }
  })

  it('the attachment approval request limit has no description beside the title, and its toggle reads Expand ▾ / Collapse ▴', async () => {
    // The accordion loads the system defaults on first expansion (20 MiB upload ceiling).
    const mib = 1024 * 1024
    const limits = {
      max_file_bytes: [20 * mib, 1, 20 * mib], max_attachments_per_doc: [200, 1, 200],
      max_pending_per_target: [10, 1, 50], max_requests_per_run: [20, 1, 100],
      max_pending_bytes_per_project: [100 * mib, mib, 1024 * mib], max_filename_bytes: [200, 16, 200],
      request_retention_days: [7, 1, 30], backup_retention_days: [7, 1, 30],
    }
    const values = { ...Object.fromEntries(Object.entries(limits).map(([key, [value]]) => [key, value])), blocked_extensions: [] }
    const bounds = { ...Object.fromEntries(Object.entries(limits).map(([key, [value, min, max]]) => [key, { default: value, min, max }])), blocked_extensions: { default: [], max_entries: 100 } }
    apiFake.on('GET /api/v1/settings/attachment-requests', apiFake.ok({ ok: true, values, defaults: values, stored: {}, bounds }))
    const w = await open(GENERAL)
    const card = w.get('[data-card="attachment-requests"]')
    expect(card.find('.fgs-sec-head .meta').exists()).toBe(false)
    expect(card.text()).not.toContain('모든 프로젝트의 기본값입니다')
    const toggle = () => w.get('[data-testid="ar-settings-toggle"]')
    expect(toggle().text()).toBe('펼치기 ▾')
    expect(toggle().attributes('aria-expanded')).toBe('false')
    await click(w, '[data-testid="ar-settings-toggle"]')
    expect(toggle().text()).toBe('접기 ▴')
    expect(toggle().attributes('aria-expanded')).toBe('true')
    await click(w, '[data-testid="ar-settings-toggle"]')
    expect(toggle().text()).toBe('펼치기 ▾')
    expect(i18n.global.t('gui.attachment_request.settings.expand', {}, { locale: 'en' })).toBe('Expand ▾')
    expect(i18n.global.t('gui.attachment_request.settings.collapse', {}, { locale: 'en' })).toBe('Collapse ▴')
    expect(i18n.global.t('gui.attachment_request.settings.expand', {}, { locale: 'ja' })).toBe('展開 ▾')
    expect(i18n.global.t('gui.attachment_request.settings.collapse', {}, { locale: 'ja' })).toBe('折りたたむ ▴')
  })
})

describe('removed cards stay removed', () => {
  it('the general screen has no verification block, even when an older server still answers its rows', async () => {
    const w = await open(GENERAL)
    expect(w.find('[data-card="verify"]').exists()).toBe(false)
    expect(w.find('[data-testid^="verify-"]').exists()).toBe(false)
    expect(w.text()).not.toContain('검증 최대 횟수')
    expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('a server without the verification rows loads the screen as before', async () => {
    delete server.rows.verify_max_runs
    delete server.rows.verify_run_timeout_sec
    const w = await open(GENERAL)
    expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
  })

  it('no title AI card, heading, select or save button; the cards are Root, work folder, Scratch, upload limit, approval request limit in that order', async () => {
    const w = await open(GENERAL)
    const cards = w.findAll('[data-card]').map((c) => c.attributes('data-card'))
    expect(cards.slice(0, 5)).toEqual(['storage-root', 'flow-work', 'scratch', 'attach-upload', 'attachment-requests'])
    expect(cards).not.toContain('title-ai')
    expect(w.find('[data-card="title-ai"]').exists()).toBe(false)
    expect(w.find('[data-testid^="title-ai-"]').exists()).toBe(false)
    expect(w.find('#sys-title-ai').exists()).toBe(false)
    expect(w.text()).not.toContain('제목 짓기 AI')
    expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('the page names no title AI and has no description line at all (ko / en / ja)', async () => {
    const w = await open(GENERAL)
    expect(w.find('.fgs-ptitle p').exists()).toBe(false)
    expect(w.get('[data-panel="system-general"]').text()).not.toMatch(/제목 짓기 AI/)
    for (const locale of ['ko', 'en', 'ja'] as const) {
      expect(i18n.global.te('gui.settings.page_sub.system_general', locale)).toBe(false)
    }
  })

  it('reads no system AI list and leaves the stored ai_title_provider (executor) untouched; a server without the row loads as before', async () => {
    let w = await open(GENERAL)
    expect(calls().some((r) => r.includes('/system/ai-settings'))).toBe(false)
    await typeInto(w, UPLOAD, '8')
    await click(w, UPLOAD_SAVE)
    expect(patches()).toEqual([{ updates: { attach_upload_max_mb: '8' } }])
    expect(server.stored('ai_title_provider')).toBe('executor')
    w.unmount()
    delete server.rows.ai_title_provider
    w = await open(GENERAL)
    expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
    expect(w.find('[data-testid="scratch-value"]').exists()).toBe(true)
    expect(w.find(UPLOAD).exists()).toBe(true)
  })
})
