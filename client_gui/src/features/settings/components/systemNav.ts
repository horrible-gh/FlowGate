import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsMenu } from '../settingsMenu'
import type { SubnavItem } from './SettingsSubnav.vue'

/** System sub-navigation (mockup 10): Operations › General · Resources › System Agent · Voice input, each
 *  listed once its screen is registered (../settingsMenu) and headed by its group. Users moved to Manage
 *  and the all-projects table to the project selection. The retired Workspace, storage, work
 *  environment, logs, security policy and system information entries are gone, and nothing is shown as
 *  a disabled "coming soon" item. */
export function useSystemNav() {
  const { t } = useI18n()
  const menu = useSettingsMenu()
  return computed<SubnavItem[]>(() => {
    const items: SubnavItem[] = []
    let group: string | undefined
    for (const page of menu.value.filter((p) => p.scope === 'system')) {
      if (page.groupKey && page.groupKey !== group) {
        group = page.groupKey
        items.push({ key: `group:${group}`, group: t(group) })
      }
      items.push({ key: page.key, label: t(page.labelKey), icon: page.icon, to: page.path })
    }
    return items
  })
}
