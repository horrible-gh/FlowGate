<template>
  <div v-if="view && view.pending_count > 0" class="restart-banner" :class="view.restart_supported ? 'amber' : 'blue'" data-testid="restart-banner">
    <div class="grow">
      <b>{{ t('gui.settings.startup.pending', { count: view.pending_count }) }}</b>
      <template v-if="!view.restart_supported"> · {{ t('gui.settings.startup.manual') }}</template>
    </div>
    <button v-if="view.restart_supported" type="button" class="fgs-btn warn" data-testid="restart-open" @click="open = true">
      {{ t('gui.settings.startup.restart_server') }}
    </button>
  </div>

  <ModalShell :open="open" size="sm" :aria-label="t('gui.settings.startup.restart_title')" @close="close">
    <div class="dlg" data-testid="restart-dialog">
      <div class="dlg-h">{{ t(restarting ? 'gui.settings.startup.restarting' : 'gui.settings.startup.restart_title') }}</div>
      <template v-if="!restarting">
        <ul class="dlg-list">
          <li v-for="line in pendingLines" :key="line.key">{{ line.label }}<template v-if="line.value !== null"> → <span class="fgs-mono">{{ line.value }}</span></template></li>
        </ul>
        <div v-if="interruptedText" class="dlg-box" data-testid="restart-interrupted">{{ interruptedText }}</div>
        <p v-if="error" class="fgs-error" role="alert">{{ error }}</p>
      </template>
      <LoadingState v-else inline size="sm" :label="t('gui.settings.startup.restart_wait')" />
    </div>
    <template #footer>
      <div v-if="!restarting" class="fgs-modal-actions">
        <button type="button" class="fgs-btn ghost" @click="close">{{ t('gui.common.cancel') }}</button>
        <button type="button" class="fgs-btn warn" data-testid="restart-confirm" @click="doRestart">{{ t('gui.settings.startup.restart') }}</button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// "N waiting for restart · Restart server" above every System screen (it used to live on Server startup settings).
// The restart button is offered only where something starts the server again (a service or a
// container); elsewhere the strip asks for a manual restart. Nothing shows while no start-time value
// waits for a restart, or for a person who cannot read them.
import { computed, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import { useAutoSettings } from './useAutoSettings'
import { useSystemStartup } from './systemStartup'
import { restartServer, serverAnswers, type StartupItem } from '../systemRuntimeApi'

const { t } = useI18n()
const auto = useAutoSettings()
const startup = useSystemStartup()
const view = startup.view
void startup.ensure()

const open = ref(false)
const restarting = ref(false)
const error = ref('')
let poll: ReturnType<typeof setTimeout> | undefined

function shown(item: StartupItem): string {
  if (item.kind === 'policy') return t(`gui.settings.startup.policies.${item.value}`)
  if (item.kind === 'bool') return t(item.value === 'true' ? 'gui.settings.auto.on' : 'gui.settings.auto.off')
  return item.value === '' ? t('gui.settings.startup.empty') : item.value
}

const pendingLines = computed(() => {
  if (!view.value) return []
  const lines: { key: string; label: string; value: string | null }[] = view.value.items
    .filter((item) => item.pending)
    .map((item) => ({ key: item.key, label: t(`gui.settings.startup.rows.${item.key}`), value: shown(item) }))
  for (const key of view.value.keys.filter((k) => k.pending)) {
    lines.push({ key: key.key, label: t(`gui.settings.startup.keys.${key.key}`), value: null })
  }
  return lines
})

const interruptedText = computed(() => {
  const counts = view.value?.interrupted
  if (!counts || (!counts.ai_runs && !counts.self_checks)) return ''
  return t('gui.settings.startup.interrupted', { ai: counts.ai_runs ?? 0, checks: counts.self_checks ?? 0 })
})

function close() {
  if (!restarting.value) open.value = false
}

async function doRestart() {
  error.value = ''
  try {
    await restartServer()
  } catch (err) {
    error.value = auto.message(err)
    return
  }
  restarting.value = true
  const deadline = Date.now() + 10 * 60 * 1000
  const check = async () => {
    if (await serverAnswers()) {
      restarting.value = false
      open.value = false
      await startup.ensure(true)
      return
    }
    if (Date.now() > deadline) {
      restarting.value = false
      error.value = t('gui.settings.startup.restart_timeout')
      return
    }
    poll = setTimeout(check, 2000)
  }
  // The server stops a moment after it answers; the first look waits for that.
  poll = setTimeout(check, 4000)
}

onBeforeUnmount(() => clearTimeout(poll))
</script>

<style scoped>
.restart-banner { display: flex; align-items: center; gap: 12px; padding: 11px 15px; border-radius: 12px; margin-bottom: 16px; font-size: 13px; border: 1px solid; }
.restart-banner .grow { flex: 1; min-width: 0; }
.restart-banner.amber { border-color: var(--fg2-theme-warn-line, #68512c); background: var(--fg2-theme-warn-bg, #2a2212); color: var(--fg2-theme-warn, #ecc77e); }
.restart-banner.blue { border-color: var(--fg2-theme-info-line, #2b4f7c); background: var(--fg2-theme-info-bg, #10263f); color: var(--fg2-theme-text-2, #bcd6f5); }
.fgs-btn.warn { background: var(--fg2-theme-warn-bg, #6b4a12); border-color: var(--fg2-theme-warn-line, #b78528); color: var(--fg2-theme-warn, #fff3d6); }
.fgs-btn.warn:hover:not(:disabled) { background: var(--fg2-theme-warn-bg, #815a17); }
.dlg { display: grid; gap: 12px; padding: 6px 2px 2px; font-size: 13px; }
.dlg-h { font-size: var(--fg2-theme-fs-title, 15px); font-weight: 700; }
.dlg-list { margin: 0; padding-left: 18px; display: grid; gap: 4px; color: var(--fg2-theme-text, #d5e3f2); }
.dlg-box { padding: 9px 12px; border-radius: var(--fg2-theme-r, 9px); background: var(--fg2-side, #0b1c2e); border: 1px solid var(--fg2-theme-line-strong, #22364d); color: var(--fg2-theme-text-2, #b7c8dc); font-size: var(--fg2-theme-fs-body, 12.5px); }

/* FlowGate theme only (theme.css). */
:where(:root[data-flowgate-theme]) .fgs-btn.warn:hover:not(:disabled) { border-color: var(--fg2-theme-warn); }
</style>
