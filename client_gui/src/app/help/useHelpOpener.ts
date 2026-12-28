// The help menus of the app frame: they open a help page and say in a toast when that did not work.
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ToastHostItem } from '@/components/ui/ToastHost.vue'
import { openHelp, type HelpPage } from '@/core/help/helpSite'

export function useHelpOpener() {
  const { t } = useI18n()
  const toasts = ref<ToastHostItem[]>([])
  let seq = 0

  function tellFailed(what: 'open_failed' | 'version_failed'): void {
    seq += 1
    toasts.value = [{ id: `help-${seq}`, message: t(`gui.help.${what}`), tone: 'danger', duration: 4000 }]
  }

  function dismissToast(id: string | number): void {
    toasts.value = toasts.value.filter((item) => item.id !== id)
  }

  async function open(page: HelpPage): Promise<void> {
    if (!(await openHelp(page))) tellFailed('open_failed')
  }

  return { open, toasts, dismissToast, tellFailed }
}
