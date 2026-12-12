import { computed, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { SettingSaveError } from '../systemRuntimeApi'

/** The "자동 저장" indicator of an auto-saving screen plus the per-line refusal messages (F113).
 *  `save` runs one request; while it is out the indicator reads "Saving", then "Saved" for a
 *  moment. A refused value turns the indicator to "저장 안 됨" and puts the rule on its line. */
export function useAutoSettings() {
  const { t, te } = useI18n()
  const state = ref<'idle' | 'saving' | 'saved' | 'error'>('idle')
  const problems = ref<Record<string, string>>({})
  let timer: ReturnType<typeof setTimeout> | undefined
  let running = 0

  const label = computed(() => {
    if (state.value === 'saving') return t('gui.settings.saving')
    if (state.value === 'saved') return t('gui.settings.auto.saved')
    if (state.value === 'error') return t('gui.settings.auto.not_saved')
    return t('gui.settings.autosave')
  })

  function message(error: unknown): string {
    if (error instanceof SettingSaveError && error.reason) {
      const key = `gui.settings.auto.reasons.${error.reason}`
      if (te(key)) return t(key, { ...error.params })
    }
    return t('gui.settings.errors.save_failed')
  }

  /** Returns true when saved. `line` is the row the refusal is shown on. */
  async function save(line: string, task: () => Promise<void>): Promise<boolean> {
    clearTimeout(timer)
    running += 1
    state.value = 'saving'
    problems.value = { ...problems.value, [line]: '' }
    try {
      await task()
      running -= 1
      if (running === 0) {
        state.value = 'saved'
        timer = setTimeout(() => { state.value = 'idle' }, 1600)
      }
      return true
    } catch (error) {
      running -= 1
      state.value = 'error'
      problems.value = { ...problems.value, [line]: message(error) }
      return false
    }
  }

  onBeforeUnmount(() => clearTimeout(timer))
  return { state, label, problems, save, message }
}
