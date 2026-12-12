import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { FLOW_WORK_DIR_DEFAULT, serveGeneral, type GeneralServer } from '@testkit/seed/features/settings/views/generalServer'
import {
  beginSession, calls, click, endSession, expectNoForeignWrites, mounted, open, patches, type as typeInto, unloadHeld,
} from '@testkit/seed/features/settings/views/systemSession'

// System › General: the Flow work folder (flow_work_dir, v02test.0186 F186-5).

const GENERAL = '/settings/system/general'
const WORK = '[data-testid="flow-work-value"]'
const WORK_SAVE = '[data-testid="flow-work-save"]'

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

describe('Flow work folder', () => {
  it('an unset value shows the default; nothing to save until it changes', async () => {
    const w = await open(GENERAL)
    const card = w.get('[data-card="flow-work"]')
    expect(card.get('h3').text()).toBe('work 경로')
    expect(card.get('label').text()).toBe('work 폴더')
    expect(workField().value).toBe(FLOW_WORK_DIR_DEFAULT)
    expect(workField().placeholder).toBe(FLOW_WORK_DIR_DEFAULT)
    expect(w.get(WORK_SAVE).attributes('disabled')).toBeDefined()
    expect(unloadHeld()).toBe(false)
  })

  it('saves flow_work_dir alone, the re-read agrees and Saved shows', async () => {
    const w = await open(GENERAL)
    await typeInto(w, WORK, '  /srv/fg/${FLOWGATE_FLOW_NUMBER}/work  ')
    expect(unloadHeld()).toBe(true)
    await click(w, WORK_SAVE)
    expect(patches()).toEqual([{ updates: { flow_work_dir: '/srv/fg/${FLOWGATE_FLOW_NUMBER}/work' } }])
    expect(calls().slice(-2)).toEqual(['PATCH /api/v1/system/settings', 'GET /api/v1/system/settings'])
    expect(server.stored('flow_work_dir')).toBe('/srv/fg/${FLOWGATE_FLOW_NUMBER}/work')
    expect(workField().value).toBe('/srv/fg/${FLOWGATE_FLOW_NUMBER}/work')
    expect(w.find('[data-testid="flow-work-saved"]').exists()).toBe(true)
    expect(w.find('[data-testid="flow-work-error"]').exists()).toBe(false)
    expect(unloadHeld()).toBe(false)
  })

  it('a stored value is shown; clearing the field and saving clears it and the field shows the default again', async () => {
    server.rows.flow_work_dir = { value: '/srv/fg/work', type: 'string' }
    const w = await open(GENERAL)
    expect(workField().value).toBe('/srv/fg/work')
    await typeInto(w, WORK, '   ')
    await click(w, WORK_SAVE)
    expect(patches()).toEqual([{ updates: { flow_work_dir: '' } }])
    expect(server.stored('flow_work_dir')).toBe('')
    expect(workField().value).toBe(FLOW_WORK_DIR_DEFAULT)
    expect(w.find('[data-testid="flow-work-saved"]').exists()).toBe(true)
    expect(w.find('[data-testid="flow-work-error"]').exists()).toBe(false)
  })

  it('a blank field over the default is not a change: nothing is sent', async () => {
    const w = await open(GENERAL)
    await typeInto(w, WORK, '')
    expect(w.get(WORK_SAVE).attributes('disabled')).toBeDefined()
    await click(w, WORK_SAVE)
    expect(patches()).toEqual([])
    expect(unloadHeld()).toBe(false)
  })

  it('an answer without `updated` is not a completed save: error, re-read, input kept', async () => {
    server.dropUpdated = true
    const w = await open(GENERAL)
    await typeInto(w, WORK, '/srv/other/work')
    await click(w, WORK_SAVE)
    expect(w.get('[data-testid="flow-work-error"]').text()).toContain('저장 결과를 확인하지 못했습니다')
    expect(w.find('[data-testid="flow-work-saved"]').exists()).toBe(false)
    expect(workField().value).toBe('/srv/other/work')
    expect(calls().slice(-2)).toEqual(['PATCH /api/v1/system/settings', 'GET /api/v1/system/settings'])
  })

  it('a re-read that disagrees is an error, not Saved', async () => {
    server.storeOther = { flow_work_dir: '/srv/elsewhere/work' }
    const w = await open(GENERAL)
    await typeInto(w, WORK, '/srv/fg/work')
    await click(w, WORK_SAVE)
    expect(w.get('[data-testid="flow-work-error"]').text()).toContain('다시 불러온 값이 저장하려던 값과 다릅니다')
    expect(w.find('[data-testid="flow-work-saved"]').exists()).toBe(false)
  })

  it('a server without the row keeps the other editors working and only this card says so', async () => {
    delete server.rows.flow_work_dir
    const w = await open(GENERAL)
    expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
    expect(w.find('[data-testid="flow-work-missing"]').exists()).toBe(true)
    expect(w.find(WORK).exists()).toBe(false)
    expect(w.find('[data-testid="scratch-value"]').exists()).toBe(true)
    expect(w.find('[data-testid="attach-upload-value"]').exists()).toBe(true)
  })

  it('typing again after a save takes the notice away; storage_root is never sent', async () => {
    const w = await open(GENERAL)
    await typeInto(w, WORK, '/srv/fg/work')
    await click(w, WORK_SAVE)
    expect(w.find('[data-testid="flow-work-saved"]').exists()).toBe(true)
    await typeInto(w, WORK, '/srv/fg/work2')
    expect(w.find('[data-testid="flow-work-saved"]').exists()).toBe(false)
    expect(patches()).toEqual([{ updates: { flow_work_dir: '/srv/fg/work' } }])
    expect(server.stored('storage_root')).toBe('/data/stored-root')
  })

  it('has its title and label in ko / en / ja', () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      expect(i18n.global.te('gui.settings.general.flow_work.title', locale)).toBe(true)
      expect(i18n.global.te('gui.settings.general.flow_work.label', locale)).toBe(true)
    }
  })
})
