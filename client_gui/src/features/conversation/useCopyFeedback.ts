// Copy button feedback: copied / failed for a moment, then back. A new text starts over.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { copyToClipboard } from '../../core/interaction/clipboard'

const FEEDBACK_MS = 1500

export function useCopyFeedback(text: () => string, host: () => HTMLElement | null) {
  const { t } = useI18n()
  const copyState = ref<'idle' | 'done' | 'failed'>('idle')
  const copyLabel = computed(() =>
    copyState.value === 'done'
      ? t('gui.conversation.message.copied')
      : copyState.value === 'failed'
        ? t('gui.conversation.message.copy_failed')
        : t('gui.conversation.message.copy'),
  )
  const copyIcon = computed(() => (copyState.value === 'done' ? '✓' : copyState.value === 'failed' ? '✕' : '⧉'))
  let timer: ReturnType<typeof setTimeout> | null = null
  let attempts = 0

  function reset(): void {
    attempts += 1
    if (timer !== null) clearTimeout(timer)
    timer = null
    copyState.value = 'idle'
  }

  async function copy(): Promise<void> {
    const attempt = ++attempts
    const copied = await copyToClipboard(text(), host())
    if (attempt !== attempts) return
    copyState.value = copied ? 'done' : 'failed'
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      copyState.value = 'idle'
    }, FEEDBACK_MS)
  }

  watch(text, reset)
  onBeforeUnmount(reset)
  return { copyState, copyLabel, copyIcon, copy }
}
