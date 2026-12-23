// A modeless window that every press of its button opens again: restored when minimized, and brought to the front.
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

export function useShownWindow(presses: () => number) {
  const shell = ref<{ bringToFront: () => void } | null>(null)
  const minimized = ref(false)
  const closed = ref(false)
  watch(presses, async () => {
    minimized.value = false
    await nextTick()
    if (!closed.value) shell.value?.bringToFront()
  }, { immediate: true })
  onBeforeUnmount(() => { closed.value = true })
  return { shell, minimized, closed }
}
