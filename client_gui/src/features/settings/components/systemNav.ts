import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsMenu } from '../settingsMenu'
import type { SubnavItem } from './SettingsSubnav.vue'
import { useSystemStartup } from './systemStartup'

/** System sub-navigation (F127-2): 서버 › 일반 · 접속 · 보안 키 · 로그 · 진단 · 음성 입력 and
 *  AI · 명령 실행 › AI 작업 · 명령 실행 · 환경변수 · PATH · 시스템 에이전트, each listed once its screen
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
