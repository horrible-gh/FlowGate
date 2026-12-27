<template>
  <ModelessShell
    :ref="(el: unknown) => setShell(tool, el as ToolWindowShell | null)"
    open
    :title="t(k('guide.window_title'), { tool: name })"
    kind="settings"
    kind-color="#94a3b8"
    :fill-screen="fillsScreen"
    :initial-width="WIDTH"
    :min-width="300"
    :min-height="100"
    @close="emit('close')"
  >
    <div :ref="(el: unknown) => setContent(tool, el as HTMLElement | null)" class="tg" :data-guide="tool">
      <p data-testid="guide-text">{{ text }}</p>
      <pre v-if="guide.command" data-testid="guide-command">{{ guide.command }}</pre>
      <div v-if="guide.reason !== 'unsupported'" class="tg-do">
        <CopyButton v-if="guide.command" :text="guide.command" :label="t(k('copy'))" :done-label="t(k('copied'))" :failed-label="t(k('copy_failed'))" />
        <a v-if="guide.url" class="fgs-btn sm tg-link" :href="guide.url" target="_blank" rel="noopener noreferrer" data-testid="guide-download">{{ t(k('guide.download'), { tool: name }) }}</a>
        <button ref="recheckButton" type="button" class="fgs-btn sm" :disabled="checking" data-testid="guide-recheck" @click="emit('recheck')">{{ t(k('recheck')) }}</button>
      </div>
    </div>
  </ModelessShell>
</template>

<script setup lang="ts">
// What a person can do about a tool that FlowGate cannot install on this server. The Tool installation screen shows it
// for one tool at a time and closes it. The window takes the focus, so that Esc closes it.
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import CopyButton from '@/components/ui/CopyButton.vue'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { useToolWindowPlace, type ToolWindowShell } from './toolWindowPlace'
import type { ToolGuide, ToolName } from './systemToolsApi'
import './settings.css'

const props = defineProps<{
  tool: ToolName
  guide: ToolGuide
  /** The tools are being read again. */
  checking: boolean
}>()
const emit = defineEmits<{ close: []; recheck: [] }>()

const WIDTH = 372

const { t } = useI18n({ useScope: 'global' })
const k = (key: string) => `gui.settings.tools.${key}`

const name = computed(() => t(k(`names.${props.tool}`)))
const text = computed(() => {
  const { reason, server } = props.guide
  if (reason !== 'unsupported') return t(k(`guide.${reason}`))
  const instead = props.tool === 'gemini' || props.tool === 'browser' ? `_${props.tool}` : ''
  return t(k(`guide.unsupported${instead}`), { server })
})

const { fillsScreen, setShell, setContent } = useToolWindowPlace(WIDTH)

const recheckButton = ref<HTMLButtonElement | null>(null)
const panel = () => document.querySelector<HTMLElement>(`[data-guide="${props.tool}"]`)?.closest<HTMLElement>('.ui-modeless-panel')
const focusPanel = () => panel()?.focus({ preventScroll: true })

onMounted(focusPanel)

// A button that is turned off loses the focus: the window holds it meanwhile.
watch(() => props.checking, (checking) => {
  if (checking && document.activeElement === recheckButton.value) focusPanel()
})
watch(() => props.checking, (checking) => {
  if (!checking && document.activeElement === panel()) recheckButton.value?.focus({ preventScroll: true })
}, { flush: 'post' })
</script>

<style scoped>
.tg {
  padding: 4px;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
  font-size: 13px;
  line-height: 1.5;
}

.tg p {
  margin: 0;
  color: var(--fg2-theme-text, #d0dfee);
  overflow-wrap: anywhere;
}

.tg pre {
  margin: 12px 0 0;
  padding: 10px 12px;
  border: 1px solid var(--fg2-theme-line-strong, #263d57);
  border-radius: 8px;
  background: var(--fg2-field, #08131f);
  color: var(--fg2-theme-text, #ebf3fe);
  font: 12px/1.5 ui-monospace, Consolas, 'Liberation Mono', monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.tg-do {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 12px;
}

.tg-link {
  text-decoration: none;
}

.tg .fgs-btn:focus-visible {
  outline: 2px solid var(--fg2-accent, #54a2ff);
  outline-offset: 2px;
}
</style>
