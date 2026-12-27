<template>
  <Button
    size="sm"
    variant="secondary"
    :disabled="!text"
    :aria-label="name"
    :data-state="state"
    @click="copy"
  ><slot :state="state"><span aria-live="polite">{{ state === 'done' ? doneLabel : state === 'failed' ? failedLabel : label }}</span></slot></Button>
</template>

<script setup lang="ts">
// Domain-free copy button: puts `text` on the clipboard and says for a moment whether that worked. The caller owns
// every word; without a text the button is disabled.
import { onBeforeUnmount, ref, watch } from 'vue'
import { copyToClipboard } from '../../core/interaction/clipboard'
import Button from './Button.vue'

const props = defineProps<{
  text: string
  label: string
  doneLabel: string
  failedLabel: string
  /** The accessible name, when `label` alone does not say what is copied. */
  name?: string
}>()
const emit = defineEmits<{ copied: [done: boolean] }>()

const FEEDBACK_MS = 1500

const state = ref<'idle' | 'done' | 'failed'>('idle')
let timer: ReturnType<typeof setTimeout> | null = null

function reset(): void {
  if (timer !== null) clearTimeout(timer)
  timer = null
  state.value = 'idle'
}

async function copy(event: MouseEvent): Promise<void> {
  const text = props.text
  // The fallback copy needs the focus, which an open modal keeps inside itself.
  const modal = (event.currentTarget as HTMLElement | null)?.closest<HTMLElement>('[data-modal-focus-scope]')
  const copied = await copyToClipboard(text, modal)
  if (text !== props.text) return
  reset()
  state.value = copied ? 'done' : 'failed'
  emit('copied', copied)
  timer = setTimeout(reset, FEEDBACK_MS)
}

watch(() => props.text, reset)
onBeforeUnmount(reset)
</script>
