import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsMenu } from '../settingsMenu'
import type { SubnavItem } from './SettingsSubnav.vue'

/** Manage sub-navigation: Users, Teams and Workspaces (settings), each listed once the server's capabilities
 *  allow it (../settingsMenu), so a person who may do none of them never sees the scope. Users needs
 *  system.user.read and, unlike the other two, is offered on an older server too (administrators). */
export function useManageNav() {
  const { t } = useI18n()
  const menu = useSettingsMenu()
  return computed<SubnavItem[]>(() =>
    menu.value
      .filter((page) => page.scope === 'manage')
      .map((page) => ({ key: page.key, label: t(page.labelKey), icon: page.icon, to: page.path })),
  )
}
