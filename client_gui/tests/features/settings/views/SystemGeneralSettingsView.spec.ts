import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { serveGeneral, type GeneralServer } from '@testkit/seed/features/settings/views/generalServer'
import {
  beginSession, calls, click, endSession, expectNoForeignWrites, go, mounted, open, patches, type as typeInto, writes,
} from '@testkit/seed/features/settings/views/systemSession'
import { serveUsers } from '@testkit/seed/features/settings/views/usersServer'
import { settle } from '@testkit/time/settle'

const GENERAL = '/settings/system/general'
const SETTINGS_GET = 'GET /api/v1/system/settings'
const ROOT_GET = 'GET /api/v1/system/storage-root'
const SETTINGS_PATCH = 'PATCH /api/v1/system/settings'
// Scratch retention is one auto-saving line: the amount and its unit, no save button.
const LINE = '[data-setting="scratch_ttl"]'
const SCRATCH = `${LINE} [data-testid="setting-input"]`
const SCRATCH_UNIT = `${LINE} [data-testid="setting-unit"]`
const PROBLEM = `${LINE} [data-testid="setting-problem"]`
const RESET = `${LINE} [data-testid="setting-reset"]`

let server: GeneralServer

beforeEach(async () => {
  await beginSession()
  server = serveGeneral()
})
afterEach(() => {
  endSession()
  expectNoForeignWrites()
})

const input = (selector: string) => mounted().get(selector).element as HTMLInputElement
const select = (selector: string) => mounted().get(selector).element as HTMLSelectElement

/** Type into the amount and leave the field (the line saves on blur). */
async function enter(value: string) {
  await typeInto(mounted(), SCRATCH, value)
  await mounted().get(SCRATCH).trigger('blur')
  await settle(5)
}

describe('system general screen', () => {
  describe('menus', () => {
    it('A: the hub system card opens General and lists its screens; General is in the sub menu without disabled rows', async () => {
      apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [] }))
      const hub = await open('/settings')
      expect(hub.get('[data-scope-card="system"] a').attributes('href')).toBe('/app/settings/system/general')
      expect(hub.get('[data-scope-card="system"]').findAll('.tag').map((t) => t.text())).toEqual(['일반', '접속', '보안 키', '로그 · 진단', '음성 입력', 'AI 작업', '명령 실행', '도구 설치', '환경변수 · PATH', '시스템 에이전트'])
      expect(hub.get('[data-scope-card="manage"] a').attributes('href')).toBe('/app/settings/manage/users')
      // the overview's needs-attention read
      expect(calls()).toEqual(['GET /api/v1/system/agents'])
      hub.unmount()
      const page = await open(GENERAL)
      expect(page.findAll('.subnav [data-subnav]').map((i) => i.attributes('data-subnav'))).toEqual(['general', 'connection', 'keys', 'logs', 'voice', 'work', 'commands', 'tools', 'env', 'agents'])
      expect(page.get('.subnav [data-subnav="general"]').attributes('aria-current')).toBe('page')
      expect(page.find('.disabled, [aria-disabled="true"]').exists()).toBe(false)
      expect(page.text()).not.toContain('준비 중')
    })
  })

  describe('storage root', () => {
    it('shows the stored and the effective Root apart, with the FLOWGATE_STORAGE_DIR notice; no Root control', async () => {
      const w = await open(GENERAL)
      expect(calls()).toEqual([ROOT_GET, SETTINGS_GET])
      expect(w.get('[data-testid="root-configured"]').text()).toBe('/data/stored-root')
      expect(w.get('[data-testid="root-effective"]').text()).toBe('/env/flowgate')
      expect(w.get('[data-testid="root-env-override"]').text()).toContain('우선 적용')
      const card = w.get('[data-card="storage-root"]')
      expect(card.findAll('input, select, textarea, button').length).toBe(0)
      // no explanatory text: no read-only note, no source line under the path
      expect(card.find('[data-testid="root-source"]').exists()).toBe(false)
      expect(card.find('.meta').exists()).toBe(false)
      expect(card.text()).not.toContain('바꾸거나 옮길 수 없습니다')
      expect(card.text()).not.toContain('적용 출처')
      expect(calls().some((r) => r.includes('/system/settings/storage-root'))).toBe(false)
      expect(writes()).toEqual([])
    })

    it('an unset stored value is "Not configured", not a path; no environment notice without the override', async () => {
      server.root = { project_id: null, configured_value: null, project_override: null, effective_value: '/srv/flowgate/storage', effective_source: 'default', env_override: false }
      const w = await open(GENERAL)
      expect(w.get('[data-testid="root-configured"]').text()).toBe('미설정')
      expect(w.get('[data-testid="root-effective"]').text()).toBe('/srv/flowgate/storage')
      expect(w.find('[data-testid="root-env-override"]').exists()).toBe(false)
    })

    it.each([403, 500])('a %s on the Root GET is an error with retry — no value, no fallback request; the settings still load', async (status) => {
      server.failRoot = status
      const w = await open(GENERAL)
      expect(w.find('[data-testid="root-error"]').exists()).toBe(true)
      expect(w.find('[data-testid="root-effective"]').exists()).toBe(false)
      expect(calls()).toEqual([ROOT_GET, SETTINGS_GET])
      expect(input(SCRATCH).value).toBe('1')
      server.failRoot = 0
      await click(w, '[data-testid="root-error"] button')
      expect(w.get('[data-testid="root-effective"]').text()).toBe('/env/flowgate')
      expect(writes()).toEqual([])
    })

    it.each([403, 500])('a %s on the settings GET shows an error, never default 1 day / 3 lines', async (status) => {
      server.failSettingsGet = status
      const w = await open(GENERAL)
      expect(w.find('[data-testid="settings-error"]').exists()).toBe(true)
      expect(w.find(SCRATCH).exists()).toBe(false)
      expect(w.find('[data-setting="attach_upload_max_mb"]').exists()).toBe(false)
      expect(w.find('[data-setting="flow_work_dir"]').exists()).toBe(false)
      expect(writes()).toEqual([])
    })
  })

  describe('scratch retention', () => {
    it('one line, no save button: 1 day; no ↺ at the default', async () => {
      const w = await open(GENERAL)
      const card = w.get('[data-card="scratch"]')
      expect(card.findAll('[data-setting]').length).toBe(1)
      expect(card.find('button.pri, [data-testid="scratch-save"]').exists()).toBe(false)
      expect(input(SCRATCH).value).toBe('1')
      expect(select(SCRATCH_UNIT).value).toBe('day')
      expect(w.findAll(`${SCRATCH_UNIT} option`).map((o) => o.attributes('value'))).toEqual(['minute', 'hour', 'day'])
      expect(w.find(RESET).exists()).toBe(false)
      expect(writes()).toEqual([])
    })

    it('1 day → 6 hour: each step is one PATCH with exactly the two keys as strings; updated and the re-read agree; re-entry shows 6 hour', async () => {
      serveUsers()
      const w = await open(GENERAL)
      // choosing a unit saves the shown amount in it at once
      await w.get(SCRATCH_UNIT).setValue('hour')
      await settle(5)
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '1', scratch_ttl_unit: 'hour' } }])
      // typing alone sends nothing; leaving the field does
      await typeInto(w, SCRATCH, '6')
      expect(patches()).toHaveLength(1)
      await w.get(SCRATCH).trigger('blur')
      await settle(5)
      expect(patches()).toEqual([
        { updates: { scratch_ttl_value: '1', scratch_ttl_unit: 'hour' } },
        { updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'hour' } },
      ])
      expect(calls()).toEqual([ROOT_GET, SETTINGS_GET, SETTINGS_PATCH, SETTINGS_GET, SETTINGS_PATCH, SETTINGS_GET])
      expect(w.get('[data-testid="autosave"]').classes()).toContain('saved')
      expect(w.find(PROBLEM).exists()).toBe(false)
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['6', 'hour'])
      expect(w.get(RESET).attributes('title')).toBe('기본값(1일)으로 되돌리기')

      await go('/settings/manage/users')
      await go(GENERAL)
      expect(input(SCRATCH).value).toBe('6')
      expect(select(SCRATCH_UNIT).value).toBe('hour')
    })

    it('a unit chosen while the amount is still being saved is sent after it: 6 hour is stored and shown, no error', async () => {
      const w = await open(GENERAL)
      await typeInto(w, SCRATCH, '6')
      const first = server.holdNextPatch()
      // Both events come before the line is drawn as disabled.
      void w.get(SCRATCH).trigger('blur')
      void w.get(SCRATCH_UNIT).setValue('hour')
      await settle(5)
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'day' } }])
      first.release()
      await settle(10)
      expect(patches()).toEqual([
        { updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'day' } },
        { updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'hour' } },
      ])
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['6', 'hour'])
      expect(input(SCRATCH).value).toBe('6')
      expect(select(SCRATCH_UNIT).value).toBe('hour')
      expect(input(SCRATCH).disabled).toBe(false)
      expect(w.find(PROBLEM).exists()).toBe(false)
      expect(w.get('[data-testid="autosave"]').classes()).toContain('saved')
    })

    it('the value and the unit chosen are sent as they are (120 minute, not 2 hour) and the line keeps showing them', async () => {
      const w = await open(GENERAL)
      await w.get(SCRATCH_UNIT).setValue('minute')
      await settle(5)
      await enter('120')
      expect(patches()).toEqual([
        { updates: { scratch_ttl_value: '1', scratch_ttl_unit: 'minute' } },
        { updates: { scratch_ttl_value: '120', scratch_ttl_unit: 'minute' } },
      ])
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['120', 'minute'])
      expect(input(SCRATCH).value).toBe('120')
      expect(select(SCRATCH_UNIT).value).toBe('minute')
      expect(w.find(PROBLEM).exists()).toBe(false)
    })

    it('a stored 120 minute is shown in its own unit; the same period in another unit (2 hour) is a change, sent as that pair', async () => {
      server.rows.scratch_ttl_value = { value: '120', type: 'integer' }
      server.rows.scratch_ttl_unit = { value: 'minute', type: 'string' }
      const w = await open(GENERAL)
      expect(input(SCRATCH).value).toBe('120')
      expect(select(SCRATCH_UNIT).value).toBe('minute')
      expect(writes()).toEqual([])
      await typeInto(w, SCRATCH, '2')
      await w.get(SCRATCH_UNIT).setValue('hour')
      await settle(5)
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '2', scratch_ttl_unit: 'hour' } }])
      expect(input(SCRATCH).value).toBe('2')
      expect(select(SCRATCH_UNIT).value).toBe('hour')
    })

    it('↺ goes back to 1 day in one PATCH', async () => {
      server.rows.scratch_ttl_value = { value: '6', type: 'integer' }
      server.rows.scratch_ttl_unit = { value: 'hour', type: 'string' }
      const w = await open(GENERAL)
      await click(w, RESET)
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '1', scratch_ttl_unit: 'day' } }])
      expect(input(SCRATCH).value).toBe('1')
      expect(select(SCRATCH_UNIT).value).toBe('day')
      expect(w.find(RESET).exists()).toBe(false)
    })

    it.each([
      ['0', '1 이상의 정수를 입력하세요.'], ['-1', '1 이상의 정수를 입력하세요.'], ['1.5', '1 이상의 정수를 입력하세요.'],
      ['abc', '1 이상의 정수를 입력하세요.'], ['', '1 이상의 정수를 입력하세요.'],
      // a leading 0 is not the server's form of a number: refused, never read as 6
      ['06', '1 이상의 정수를 입력하세요.'], ['007', '1 이상의 정수를 입력하세요.'],
      ['999999999999999999', '값이 너무 큽니다.'],
    ])('value %j (unit day) is refused on the line (%s): no request is sent', async (value, message) => {
      const w = await open(GENERAL)
      await enter(value)
      expect(w.get(PROBLEM).text()).toBe(message)
      expect(patches()).toEqual([])
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['1', 'day'])
    })

    it('"06" + Enter over 1 day only shows the rule: no PATCH, the input stays', async () => {
      const w = await open(GENERAL, true)
      const field = w.get(SCRATCH)
      const element = field.element as HTMLInputElement
      element.focus()
      await field.setValue('06')
      await field.trigger('keydown', { key: 'Enter' })
      await settle(5)
      expect(w.get(PROBLEM).text()).toBe('1 이상의 정수를 입력하세요.')
      expect(input(SCRATCH).value).toBe('06')
      expect(writes()).toEqual([])
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['1', 'day'])
    })

    it('unit "week" cannot be chosen: the select only offers minute / hour / day', async () => {
      const w = await open(GENERAL)
      const unit = select(SCRATCH_UNIT)
      expect([...unit.options].map((o) => o.value)).toEqual(['minute', 'hour', 'day'])
      expect(w.find('[data-setting="scratch_ttl"] option[value="week"]').exists()).toBe(false)
      expect(patches()).toEqual([])
    })

    it('the largest period the server accepts is sendable; one minute more is not', async () => {
      const w = await open(GENERAL)
      await w.get(SCRATCH_UNIT).setValue('minute')
      await settle(5)
      await enter('1440000000000')
      expect(w.get(PROBLEM).text()).toBe('값이 너무 큽니다.')
      await enter('1439999999999')
      expect(w.find(PROBLEM).exists()).toBe(false)
      expect(patches()).toEqual([
        { updates: { scratch_ttl_value: '1', scratch_ttl_unit: 'minute' } },
        { updates: { scratch_ttl_value: '1439999999999', scratch_ttl_unit: 'minute' } },
      ])
    })

    it('while a save is out the line is locked: no second PATCH', async () => {
      const w = await open(GENERAL)
      const out = server.holdNextPatch()
      await enter('2')
      expect(input(SCRATCH).disabled).toBe(true)
      expect(select(SCRATCH_UNIT).disabled).toBe(true)
      expect(w.get('[data-testid="autosave"]').classes()).toContain('saving')
      expect(patches()).toHaveLength(1)
      out.release()
      await settle(5)
      expect(input(SCRATCH).disabled).toBe(false)
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '2', scratch_ttl_unit: 'day' } }])
    })

    it('a stored unit the server would not accept (week) stays on the line with its rule; choosing a unit saves a valid pair', async () => {
      server.rows.scratch_ttl_unit = { value: 'week', type: 'string' }
      const w = await open(GENERAL)
      expect(input(SCRATCH).value).toBe('1')
      expect(select(SCRATCH_UNIT).value).toBe('')
      expect(w.get(PROBLEM).text()).toBe('단위는 분 · 시간 · 일 중에서 고르세요.')
      expect(w.find(RESET).exists()).toBe(true)
      // a new value alone is still a week: nothing is sent
      await enter('3')
      expect(w.get(PROBLEM).text()).toBe('단위는 분 · 시간 · 일 중에서 고르세요.')
      expect(patches()).toEqual([])
      await w.get(SCRATCH_UNIT).setValue('day')
      await settle(5)
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '3', scratch_ttl_unit: 'day' } }])
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['3', 'day'])
      expect(w.find(PROBLEM).exists()).toBe(false)
      expect(input(SCRATCH).value).toBe('3')
      expect(select(SCRATCH_UNIT).value).toBe('day')
      expect(w.get('[data-testid="autosave"]').classes()).toContain('saved')
    })

    it('a stored value the server would not accept stays on the line with its rule; ↺ saves 1 day over it', async () => {
      server.rows.scratch_ttl_value = { value: '0', type: 'integer' }
      const w = await open(GENERAL)
      expect(input(SCRATCH).value).toBe('0')
      expect(select(SCRATCH_UNIT).value).toBe('day')
      expect(w.get(PROBLEM).text()).toBe('1 이상의 정수를 입력하세요.')
      expect(w.find('[data-setting="attach_upload_max_mb"] [data-testid="setting-input"]').exists()).toBe(true)
      await click(w, RESET)
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '1', scratch_ttl_unit: 'day' } }])
      expect(w.find(PROBLEM).exists()).toBe(false)
      expect(input(SCRATCH).value).toBe('1')
      expect(w.find(RESET).exists()).toBe(false)
    })
  })

  describe('a save that cannot be confirmed', () => {
    async function saveSixHours() {
      server.rows.scratch_ttl_unit = { value: 'hour', type: 'string' }
      const w = await open(GENERAL)
      await enter('6')
      return w
    }

    it('the store fails on the second key: 500, both keys unchanged, an error on the line, input kept, no second or compensating PATCH', async () => {
      server.failSecondWrite = true
      const w = await saveSixHours()
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'hour' } }])
      expect(w.find(PROBLEM).exists()).toBe(true)
      expect(w.get('[data-testid="autosave"]').classes()).toContain('error')
      expect(input(SCRATCH).value).toBe('6')
      expect(select(SCRATCH_UNIT).value).toBe('hour')
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['1', 'hour'])
      expect(writes()).toEqual([SETTINGS_PATCH])
    })

    it('an answer without `updated` is not a completed save: error, re-read, input kept', async () => {
      server.dropUpdated = true
      const w = await saveSixHours()
      expect(w.get(PROBLEM).text()).toContain('저장 결과를 확인하지 못했습니다')
      expect(w.get('[data-testid="autosave"]').classes()).toContain('error')
      expect(input(SCRATCH).value).toBe('6')
      expect(select(SCRATCH_UNIT).value).toBe('hour')
      expect(calls().slice(-2)).toEqual([SETTINGS_PATCH, SETTINGS_GET])
      expect(writes()).toEqual([SETTINGS_PATCH])
    })

    it('a re-read that disagrees (5 hour) is not a completed save: the input stays 6 hour and the same input can be sent again', async () => {
      server.storeOther = { scratch_ttl_value: '5' }
      const w = await saveSixHours()
      expect(w.get(PROBLEM).text()).toContain('다시 불러온 값이 저장하려던 값과 다릅니다')
      expect(w.get('[data-testid="autosave"]').classes()).toContain('error')
      expect(input(SCRATCH).value).toBe('6')
      expect(select(SCRATCH_UNIT).value).toBe('hour')
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['5', 'hour'])
      // retry: leaving the field again sends the kept input
      server.storeOther = null
      await w.get(SCRATCH).trigger('blur')
      await settle(5)
      expect(patches()).toEqual([
        { updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'hour' } },
        { updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'hour' } },
      ])
      expect(w.find(PROBLEM).exists()).toBe(false)
      expect(w.get('[data-testid="autosave"]').classes()).toContain('saved')
      expect(input(SCRATCH).value).toBe('6')
    })

    it('a re-read with another unit keeps the unit chosen too', async () => {
      server.storeOther = { scratch_ttl_unit: 'day' }
      const w = await saveSixHours()
      expect(w.get(PROBLEM).text()).toContain('다시 불러온 값이 저장하려던 값과 다릅니다')
      expect(input(SCRATCH).value).toBe('6')
      expect(select(SCRATCH_UNIT).value).toBe('hour')
    })
  })

  describe('the AI repeat limit is gone', () => {
    it('no repeat card, input, save button, lowering notice or modal; the row an older server still answers is ignored', async () => {
      const w = await open(GENERAL)
      expect(w.find('[data-card="repeat"]').exists()).toBe(false)
      expect(w.find('[data-testid^="repeat-"]').exists()).toBe(false)
      expect(w.text()).not.toContain('AI 반복 상한')
      expect(w.text()).not.toContain('최대 반복 횟수')
      expect(w.text()).not.toContain('(시스템)')
      expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
      expect(writes()).toEqual([])
    })

    it('a server without the ai_repeat_count_max row loads the screen as before', async () => {
      delete server.rows.ai_repeat_count_max
      const w = await open(GENERAL)
      expect(w.find('[data-testid="settings-error"]').exists()).toBe(false)
      expect(input(SCRATCH).value).toBe('1')
    })
  })
})
