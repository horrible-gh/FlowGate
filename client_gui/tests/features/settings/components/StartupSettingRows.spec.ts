import { defineComponent, h } from 'vue'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import StartupSettingRows from '@/features/settings/components/StartupSettingRows.vue'
import { useAutoSettings } from '@/features/settings/components/useAutoSettings'
import type { StartupView } from '@/features/settings/systemRuntimeApi'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { STARTUP_ROUTE, STARTUP_VIEW, signInDelegated, signOutDelegated } from '@testkit/seed/features/settings/components/startupFixtures'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(signInDelegated)
afterEach(signOutDelegated)

describe('the two folders of the general settings screen carry no hint', () => {
  it('the storage folder and the design reopen folder keep the restart tag without a hint line; other screens keep theirs', async () => {
    apiFake.on(STARTUP_ROUTE, apiFake.ok({
      ...STARTUP_VIEW,
      items: [
        { key: 'storage_dir', kind: 'path', applied: '/srv/fg', value: '/srv/fg', default: null, pending: false },
        { key: 'design_reopen_dir', kind: 'path', applied: '', value: '', default: null, pending: false },
        { key: 'node_id', kind: 'str', applied: '', value: '', default: null, pending: false },
      ],
    } as unknown as StartupView))
    const Host = defineComponent({
      setup() {
        const auto = useAutoSettings()
        return () => h('div', [h(StartupSettingRows, { keys: ['storage_dir', 'design_reopen_dir', 'node_id'], auto })])
      },
    })
    const { wrapper } = await mountApp(Host)
    await waitUntil(() => wrapper.find('[data-setting="node_id"]').exists())
    for (const key of ['storage_dir', 'design_reopen_dir']) {
      const row = wrapper.get(`[data-setting="${key}"]`)
      expect(row.get('.asr-tag').text()).toBe('재시작 필요')
      expect(row.findAll('.fgs-row-label small')).toHaveLength(0)
    }
    expect(wrapper.get('[data-setting="node_id"] .fgs-row-label small').text()).toBe('비우면 PC 이름.')
    for (const locale of ['ko', 'en', 'ja'] as const) {
      expect(i18n.global.te('gui.settings.startup.hints.storage_dir', locale)).toBe(false)
      expect(i18n.global.te('gui.settings.startup.hints.design_reopen_dir', locale)).toBe(false)
    }
  })
})
