import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsMenu } from '../settingsMenu'
import type { SubnavItem } from './SettingsSubnav.vue'

/** My Settings sub-navigation: Account · Display and Security · Sessions, taken from
 *  the shared settings menu (../settingsMenu) like the System one, so both follow the routes. */
export function useMeNav() {
  const { t } = useI18n()
  const menu = useSettingsMenu()
  return computed<SubnavItem[]>(() =>
    menu.value
      .filter((page) => page.scope === 'me')
      .map((page) => ({ key: page.key, label: t(page.labelKey), icon: page.icon, to: page.path })),
  )
}
