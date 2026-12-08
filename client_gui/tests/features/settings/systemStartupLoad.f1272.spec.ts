import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

// F127-2 (rework): the start-time values (/system/startup-settings) are read once for every System screen.
// A failed read is reported with a retry on the screen that shows them (StartupLoadState) instead of the lines
// silently missing, and it no longer throws away what was read before.

vi.mock('@/features/settings/systemRuntimeApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/settings/systemRuntimeApi')>()
  return { ...actual, getStartupSettings: vi.fn() }
})

import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import StartupLoadState from '@/features/settings/components/StartupLoadState.vue'
import StartupSettingRows from '@/features/settings/components/StartupSettingRows.vue'
import { resetSystemStartup, useSystemStartup } from '@/features/settings/components/systemStartup'
import { useAutoSettings } from '@/features/settings/components/useAutoSettings'
import * as runtimeApi from '@/features/settings/systemRuntimeApi'
import { SettingSaveError, type StartupView } from '@/features/settings/systemRuntimeApi'
import { parseCapabilities, setSystemCapabilities } from '@shared/permissions/capabilities'
import { SYSTEM_ACTIONS, resetCapabilities, wireBlock } from '../../helpers/capabilities'

registerAppMessages(i18n)
const getStartup = vi.mocked(runtimeApi.getStartupSettings)

const grantSystem = (allowed: readonly string[]) => setSystemCapabilities(parseCapabilities(wireBlock(
  SYSTEM_ACTIONS, null, Object.fromEntries(SYSTEM_ACTIONS.filter((a) => !allowed.includes(a)).map((a) => [a, { reason: 'system_admin_only' }])))))

const VIEW = {
  items: [{ key: 'port', kind: 'int', value: '8000', default: '8000', pending: false }],
  keys: [],
  pending_count: 0,
  restart_supported: false,
  interrupted: { ai_runs: null, self_checks: null },
  agent_count: null,
} as unknown as StartupView

function mountState() {
  return mount(
    defineComponent({
      setup() {
        const auto = useAutoSettings()
        return () => h(StartupLoadState, { keys: ['port'], auto })
      },
    }),
    { global: { plugins: [i18n] } },
  )
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  getStartup.mockReset()
  resetSystemStartup()
  resetCapabilities()
  setCurrentUser({ username: 'delegated', email: null, isAdmin: false })
  grantSystem(['system.settings.read', 'system.settings.manage'])
})

afterEach(() => {
  resetSystemStartup()
  resetCapabilities()
  setCurrentUser(null)
})

// A screen left mounted would read again when the next test resets the shared view.
enableAutoUnmount(afterEach)

describe('the shared start-time view', () => {
  it('a failed read keeps the error and the view read before; the retry reads again', async () => {
    const startup = useSystemStartup()
    getStartup.mockResolvedValueOnce(VIEW)
    await startup.ensure()
    expect(startup.item('port')?.value).toBe('8000')

    getStartup.mockRejectedValueOnce(new SettingSaveError(null, null, {}, 500))
    await startup.ensure(true)
    expect(startup.status.value).toBe('error')
    expect(startup.error.value).toBeInstanceOf(SettingSaveError)
    expect(startup.item('port')?.value).toBe('8000')

    getStartup.mockResolvedValueOnce(VIEW)
    await startup.ensure(true)
    expect(startup.status.value).toBe('ready')
    expect(startup.error.value).toBeNull()
  })

  it('an older server without the API (404) is not an error to retry', async () => {
    const startup = useSystemStartup()
    getStartup.mockRejectedValueOnce(new SettingSaveError(null, null, {}, 404))
    await startup.ensure()
    expect(startup.status.value).toBe('unsupported')
    await startup.ensure()
    expect(getStartup).toHaveBeenCalledTimes(1)
  })

  it('a read-only account never reads them', async () => {
    grantSystem(['system.settings.read'])
    await useSystemStartup().ensure()
    expect(getStartup).not.toHaveBeenCalled()
  })
})

describe('StartupLoadState', () => {
  it('shows the failed read with a retry, and nothing once the retry has read the values', async () => {
    getStartup.mockRejectedValueOnce(new SettingSaveError(null, null, {}, 500))
    const w = mountState()
    await flushPromises()
    expect(w.find('[data-testid="startup-load-error"]').exists()).toBe(true)

    getStartup.mockResolvedValueOnce(VIEW)
    await w.get('[data-testid="startup-retry"]').trigger('click')
    await flushPromises()
    expect(getStartup).toHaveBeenCalledTimes(2)
    expect(w.find('[data-testid="startup-load-error"]').exists()).toBe(false)
    expect(w.find('[data-testid="startup-loading"]').exists()).toBe(false)
  })

  it('draws nothing for a read-only account', async () => {
    grantSystem(['system.settings.read'])
    const w = mountState()
    await flushPromises()
    expect(w.html()).not.toContain('startup-load-error')
    expect(getStartup).not.toHaveBeenCalled()
  })
})

describe('v02test.0162 F162-4 — the two folders of 시스템 › 일반 carry no hint', () => {
  it('저장소 폴더 · 설계 재열기 폴더 keep the 재시작 필요 tag without a hint line; other screens keep theirs', async () => {
    getStartup.mockResolvedValueOnce({
      ...VIEW,
      items: [
        { key: 'storage_dir', kind: 'path', applied: '/srv/fg', value: '/srv/fg', default: null, pending: false },
        { key: 'design_reopen_dir', kind: 'path', applied: '', value: '', default: null, pending: false },
        { key: 'node_id', kind: 'str', applied: '', value: '', default: null, pending: false },
      ],
    } as unknown as StartupView)
    const w = mount(
      defineComponent({
        setup() {
          const auto = useAutoSettings()
          return () => h('div', [h(StartupSettingRows, { keys: ['storage_dir', 'design_reopen_dir', 'node_id'], auto })])
        },
      }),
      { global: { plugins: [i18n] } },
    )
    await flushPromises()
    for (const key of ['storage_dir', 'design_reopen_dir']) {
      const row = w.get(`[data-setting="${key}"]`)
      expect(row.get('.asr-tag').text()).toBe('재시작 필요')
      expect(row.findAll('.fgs-row-label small')).toHaveLength(0)
    }
    expect(w.get('[data-setting="node_id"] .fgs-row-label small').text()).toBe('비우면 PC 이름.')
    for (const locale of ['ko', 'en', 'ja'] as const) {
      expect(i18n.global.te('gui.settings.startup.hints.storage_dir', locale)).toBe(false)
      expect(i18n.global.te('gui.settings.startup.hints.design_reopen_dir', locale)).toBe(false)
    }
  })
})
