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

describe('system general screen', () => {
  describe('menus', () => {
    it('A: the hub system card opens General and lists its screens; General is in the sub menu without disabled rows', async () => {
      apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [] }))
      const hub = await open('/settings')
      expect(hub.get('[data-scope-card="system"] a').attributes('href')).toBe('/app/settings/system/general')
      expect(hub.get('[data-scope-card="system"]').findAll('.tag').map((t) => t.text())).toEqual(['일반', '접속', '보안 키', '로그 · 진단', '음성 입력', 'AI 작업', '명령 실행', '환경변수 · PATH', '시스템 에이전트'])
      expect(hub.get('[data-scope-card="manage"] a').attributes('href')).toBe('/app/settings/manage/users')
      // the overview's needs-attention read
      expect(calls()).toEqual(['GET /api/v1/system/agents'])
      hub.unmount()
      const page = await open(GENERAL)
      expect(page.findAll('.subnav [data-subnav]').map((i) => i.attributes('data-subnav'))).toEqual(['general', 'connection', 'keys', 'logs', 'voice', 'work', 'commands', 'env', 'agents'])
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
      expect(input('[data-testid="scratch-value"]').value).toBe('7')
      server.failRoot = 0
      await click(w, '[data-testid="root-error"] button')
      expect(w.get('[data-testid="root-effective"]').text()).toBe('/env/flowgate')
      expect(writes()).toEqual([])
    })

    it.each([403, 500])('a %s on the settings GET shows an error, never default 7 day / 3 editors', async (status) => {
      server.failSettingsGet = status
      const w = await open(GENERAL)
      expect(w.find('[data-testid="settings-error"]').exists()).toBe(true)
      expect(w.find('[data-testid="scratch-value"]').exists()).toBe(false)
      expect(w.find('[data-testid="repeat-value"]').exists()).toBe(false)
      expect(writes()).toEqual([])
    })
  })

  describe('scratch retention', () => {
    it('7 day → 6 hour: one PATCH with exactly the two keys as strings, updated and the re-read agree, re-entry shows 6 hour', async () => {
      serveUsers()
      const w = await open(GENERAL)
      expect(input('[data-testid="scratch-value"]').value).toBe('7')
      expect(select('[data-testid="scratch-unit"]').value).toBe('day')
      expect(w.findAll('[data-testid="scratch-unit"] option').map((o) => o.attributes('value'))).toEqual(['minute', 'hour', 'day'])
      // unchanged
      expect(w.get('[data-testid="scratch-save"]').attributes('disabled')).toBeDefined()
      await typeInto(w, '[data-testid="scratch-value"]', '6')
      await w.get('[data-testid="scratch-unit"]').setValue('hour')
      await click(w, '[data-testid="scratch-save"]')
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'hour' } }])
      expect(calls()).toEqual([ROOT_GET, SETTINGS_GET, SETTINGS_PATCH, SETTINGS_GET])
      expect(w.find('[data-testid="scratch-saved"]').exists()).toBe(true)
      expect(w.find('[data-testid="scratch-error"]').exists()).toBe(false)
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['6', 'hour'])
      expect(w.get('[data-testid="scratch-save"]').attributes('disabled')).toBeDefined()

      await go('/settings/manage/users')
      await go(GENERAL)
      expect(input('[data-testid="scratch-value"]').value).toBe('6')
      expect(select('[data-testid="scratch-unit"]').value).toBe('hour')
    })

    it.each([['0'], ['-1'], ['1.5'], ['abc'], [''], ['999999999999999999']])('value %j (unit day) is refused on screen: no request is sent', async (value) => {
      const w = await open(GENERAL)
      await typeInto(w, '[data-testid="scratch-value"]', value)
      expect(w.find('[data-testid="scratch-invalid"]').exists()).toBe(true)
      expect(w.get('[data-testid="scratch-save"]').attributes('disabled')).toBeDefined()
      await click(w, '[data-testid="scratch-save"]')
      expect(patches()).toEqual([])
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['7', 'day'])
    })

    it('unit "week" cannot be chosen: the select only offers minute / hour / day', async () => {
      const w = await open(GENERAL)
      const unit = select('[data-testid="scratch-unit"]')
      expect([...unit.options].map((o) => o.value)).not.toContain('week')
      // not an option → nothing selectable
      unit.value = 'week'
      await w.get('[data-testid="scratch-unit"]').trigger('change')
      await click(w, '[data-testid="scratch-save"]')
      expect(patches()).toEqual([])
    })

    it('the largest pair the server accepts is sendable; one minute more is not', async () => {
      const w = await open(GENERAL)
      await typeInto(w, '[data-testid="scratch-value"]', '1440000000000')
      await w.get('[data-testid="scratch-unit"]').setValue('minute')
      expect(w.find('[data-testid="scratch-invalid"]').text()).toBe('값이 너무 큽니다.')
      await typeInto(w, '[data-testid="scratch-value"]', '1439999999999')
      expect(w.find('[data-testid="scratch-invalid"]').exists()).toBe(false)
      await click(w, '[data-testid="scratch-save"]')
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '1439999999999', scratch_ttl_unit: 'minute' } }])
    })

    it('a second click while saving sends no second PATCH', async () => {
      const w = await open(GENERAL)
      await typeInto(w, '[data-testid="scratch-value"]', '2')
      const out = server.holdNextPatch()
      await w.get('[data-testid="scratch-save"]').trigger('click')
      await settle(3)
      expect(w.get('[data-testid="scratch-save"]').attributes('disabled')).toBeDefined()
      await w.get('[data-testid="scratch-save"]').trigger('click')
      expect(patches()).toHaveLength(1)
      out.release()
      await settle(5)
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '2', scratch_ttl_unit: 'day' } }])
    })
  })

  describe('a save that cannot be confirmed', () => {
    async function saveSixHours() {
      const w = await open(GENERAL)
      await typeInto(w, '[data-testid="scratch-value"]', '6')
      await w.get('[data-testid="scratch-unit"]').setValue('hour')
      await click(w, '[data-testid="scratch-save"]')
      return w
    }

    it('the store fails on the second key: 500, both keys unchanged, no success, input kept, no second or compensating PATCH', async () => {
      server.failSecondWrite = true
      const w = await saveSixHours()
      expect(patches()).toEqual([{ updates: { scratch_ttl_value: '6', scratch_ttl_unit: 'hour' } }])
      expect(w.find('[data-testid="scratch-error"]').exists()).toBe(true)
      expect(w.find('[data-testid="scratch-saved"]').exists()).toBe(false)
      expect(input('[data-testid="scratch-value"]').value).toBe('6')
      expect(select('[data-testid="scratch-unit"]').value).toBe('hour')
      expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['7', 'day'])
      expect(writes()).toEqual([SETTINGS_PATCH])
    })

    it('an answer without `updated` is not a completed save: error, re-read, input kept', async () => {
      server.dropUpdated = true
      const w = await saveSixHours()
      expect(w.get('[data-testid="scratch-error"]').text()).toContain('저장 결과를 확인하지 못했습니다')
      expect(w.find('[data-testid="scratch-saved"]').exists()).toBe(false)
      expect(calls().slice(-2)).toEqual([SETTINGS_PATCH, SETTINGS_GET])
      expect(writes()).toEqual([SETTINGS_PATCH])
    })

    it('a re-read that disagrees with the answer is not a completed save', async () => {
      server.storeOther = { scratch_ttl_value: '5' }
      const w = await saveSixHours()
      expect(w.get('[data-testid="scratch-error"]').text()).toContain('다시 불러온 값이 저장하려던 값과 다릅니다')
      expect(w.find('[data-testid="scratch-saved"]').exists()).toBe(false)
      expect(input('[data-testid="scratch-value"]').value).toBe('6')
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
      expect(input('[data-testid="scratch-value"]').value).toBe('7')
    })
  })
})
