import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsMenu } from '../settingsMenu'
import type { SubnavItem } from './SettingsSubnav.vue'
import { useSystemStartup } from './systemStartup'

/** System sub-navigation: Server › General · Connection · Security keys · Log · Diagnostics · Voice input · Tool installation and
 *  AI · Command execution › AI work · Command execution · Environment variables · PATH · System agents, each listed once its screen
 *  is registered (../settingsMenu) and headed by its group. The menu is split by what a setting is
 *  about, never by whether it needs a restart: a screen's start-time values waiting for a restart are
 *  counted in amber after its name (./systemStartup). Nothing is shown as a disabled item. */
export function useSystemNav() {
  const { t } = useI18n()
  const menu = useSettingsMenu()
  const { pendingByScreen } = useSystemStartup()
  return computed<SubnavItem[]>(() => {
    const items: SubnavItem[] = []
    let group: string | undefined
    for (const page of menu.value.filter((p) => p.scope === 'system')) {
      if (page.groupKey && page.groupKey !== group) {
        group = page.groupKey
        items.push({ key: `group:${group}`, group: t(group) })
      }
      const badge = pendingByScreen.value[page.key]
      items.push({ key: page.key, label: t(page.labelKey), icon: page.icon, to: page.path, ...(badge ? { badge } : {}) })
    }
    return items
  })
}
