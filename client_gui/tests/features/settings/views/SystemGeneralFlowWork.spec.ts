import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { FLOW_WORK_DIR_DEFAULT, serveGeneral, type GeneralServer } from '@testkit/seed/features/settings/views/generalServer'
import {
  beginSession, calls, click, endSession, expectNoForeignWrites, mounted, open, patches, type as typeInto, unloadHeld,
} from '@testkit/seed/features/settings/views/systemSession'
import { settle } from '@testkit/time/settle'

// System › General: the Flow work folder (flow_work_dir, v02test.0186 F186-5), one auto-saving line (F186-8).

const GENERAL = '/settings/system/general'
const LINE = '[data-setting="flow_work_dir"]'
const WORK = `${LINE} [data-testid="setting-input"]`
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

const workField = () => mounted().get(WORK).element as HTMLInputElement

/** Type into the field and leave it (the line saves on blur). */
async function enter(value: string) {
  await typeInto(mounted(), WORK, value)
  await mounted().get(WORK).trigger('blur')
  await settle(5)
}

describe('Flow work folder', () => {
  it('one line without a save button; an unset value shows the default, no ↺, nothing sent', async () => {
    const w = await open(GENERAL)
    const card = w.get('[data-card="flow-work"]')
    expect(card.get('h3').text()).toBe('work 경로')
    expect(card.get('label').text()).toBe('work 폴더')
    expect(card.findAll('[data-setting]').length).toBe(1)
    expect(card.find('button.pri, [data-testid="flow-work-save"]').exists()).toBe(false)
    expect(workField().value).toBe(FLOW_WORK_DIR_DEFAULT)
    expect(w.find(RESET).exists()).toBe(false)
    expect(patches()).toEqual([])
    expect(unloadHeld()).toBe(false)
  })

  it('as wide as the storage folder line; the whole value shows on hover', async () => {
    const w = await open(GENERAL)
    expect(w.get(WORK).classes()).toContain('wide')
    expect(w.get(WORK).attributes('title')).toBe(FLOW_WORK_DIR_DEFAULT)
    await typeInto(w, WORK, '/srv/a/very/long/path/that/does/not/fit/in/the/field/${FLOWGATE_FLOW_NUMBER}/work')
    expect(w.get(WORK).attributes('title')).toBe('/srv/a/very/long/path/that/does/not/fit/in/the/field/${FLOWGATE_FLOW_NUMBER}/work')
  })

  it('typing alone sends nothing; leaving the field saves flow_work_dir alone, the re-read agrees, ↺ appears', async () => {
    const w = await open(GENERAL)
    await typeInto(w, WORK, '  /srv/fg/${FLOWGATE_FLOW_NUMBER}/work  ')
    expect(patches()).toEqual([])
    expect(unloadHeld()).toBe(false)
    await w.get(WORK).trigger('blur')
    await settle(5)
    expect(patches()).toEqual([{ updates: { flow_work_dir: '/srv/fg/${FLOWGATE_FLOW_NUMBER}/work' } }])
    expect(calls().slice(-2)).toEqual(['PATCH /api/v1/system/settings', 'GET /api/v1/system/settings'])
    expect(server.stored('flow_work_dir')).toBe('/srv/fg/${FLOWGATE_FLOW_NUMBER}/work')
    expect(workField().value).toBe('/srv/fg/${FLOWGATE_FLOW_NUMBER}/work')
    expect(w.get('[data-testid="autosave"]').classes()).toContain('saved')
    expect(w.find(PROBLEM).exists()).toBe(false)
    expect(w.find(RESET).exists()).toBe(true)
  })

  it('Enter saves too', async () => {
    const w = await open(GENERAL, true)
    const field = w.get(WORK)
    const element = field.element as HTMLInputElement
    element.focus()
    await field.setValue('/srv/fg/work')
    await field.trigger('keydown', { key: 'Enter' })
    await settle(5)
    expect(patches()).toEqual([{ updates: { flow_work_dir: '/srv/fg/work' } }])
  })

  it('a stored value is shown; clearing the field saves a blank value and the line shows the default again', async () => {
    server.rows.flow_work_dir = { value: '/srv/fg/work', type: 'string' }
    const w = await open(GENERAL)
    expect(workField().value).toBe('/srv/fg/work')
    await enter('   ')
    expect(patches()).toEqual([{ updates: { flow_work_dir: '' } }])
    expect(server.stored('flow_work_dir')).toBe('')
    expect(workField().value).toBe(FLOW_WORK_DIR_DEFAULT)
    expect(w.find(PROBLEM).exists()).toBe(false)
    expect(w.find(RESET).exists()).toBe(false)
  })

  it('↺ goes back to the default by clearing the stored value', async () => {
    server.rows.flow_work_dir = { value: '/srv/fg/work', type: 'string' }
    const w = await open(GENERAL)
    expect(w.get(RESET).attributes('title')).toContain(FLOW_WORK_DIR_DEFAULT)
    await click(w, RESET)
    expect(patches()).toEqual([{ updates: { flow_work_dir: '' } }])
    expect(workField().value).toBe(FLOW_WORK_DIR_DEFAULT)
    expect(w.find(RESET).exists()).toBe(false)
  })

  it('a blank field over the default is not a change: nothing is sent and the default shows again', async () => {
    await open(GENERAL)
    await enter('')
    expect(patches()).toEqual([])
    expect(workField().value).toBe(FLOW_WORK_DIR_DEFAULT)
  })

  it('an answer without `updated` is not a completed save: error on the line, re-read, input kept', async () => {
    server.dropUpdated = true
    const w = await open(GENERAL)
    await enter('/srv/other/work')
    expect(w.get(PROBLEM).text()).toContain('저장 결과를 확인하지 못했습니다')
    expect(w.get('[data-testid="autosave"]').classes()).toContain('error')
    expect(workField().value).toBe('/srv/other/work')
    expect(calls().slice(-2)).toEqual(['PATCH /api/v1/system/settings', 'GET /api/v1/system/settings'])
  })

  it('a re-read that disagrees is an error, not Saved; the input stays and can be sent again', async () => {
    server.storeOther = { flow_work_dir: '/srv/elsewhere/work' }
    const w = await open(GENERAL)
    await enter('/srv/fg/work')
    expect(w.get(PROBLEM).text()).toContain('다시 불러온 값이 저장하려던 값과 다릅니다')
    expect(w.get('[data-testid="autosave"]').classes()).toContain('error')
    expect(server.stored('flow_work_dir')).toBe('/srv/elsewhere/work')
    expect(workField().value).toBe('/srv/fg/work')
    server.storeOther = null
    await w.get(WORK).trigger('blur')
    await settle(5)
    expect(patches()).toEqual([{ updates: { flow_work_dir: '/srv/fg/work' } }, { updates: { flow_work_dir: '/srv/fg/work' } }])
    expect(w.find(PROBLEM).exists()).toBe(false)
    expect(w.get('[data-testid="autosave"]').classes()).toContain('saved')
    expect(workField().value).toBe('/srv/fg/work')
  })

  it('a server without the row keeps the other lines working and only this card says so', async () => {
    delete server.rows.flow_work_dir
    const w = await open(GENERAL)
    expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
    expect(w.find('[data-testid="flow-work-missing"]').exists()).toBe(true)
    expect(w.find(WORK).exists()).toBe(false)
    expect(w.find('[data-setting="scratch_ttl"] [data-testid="setting-input"]').exists()).toBe(true)
    expect(w.find('[data-setting="attach_upload_max_mb"] [data-testid="setting-input"]').exists()).toBe(true)
  })

  it('storage_root is never sent', async () => {
    await open(GENERAL)
    await enter('/srv/fg/work')
    await enter('/srv/fg/work2')
    expect(patches()).toEqual([{ updates: { flow_work_dir: '/srv/fg/work' } }, { updates: { flow_work_dir: '/srv/fg/work2' } }])
    expect(server.stored('storage_root')).toBe('/data/stored-root')
  })

  it('has its title and label in ko / en / ja', () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      expect(i18n.global.te('gui.settings.general.flow_work.title', locale)).toBe(true)
      expect(i18n.global.te('gui.settings.general.flow_work.label', locale)).toBe(true)
    }
  })
})
