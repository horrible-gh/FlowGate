<template>
  <ModalShell :open="true" tab-only surface-class="agent-download-dialog" @close="emit('close')">
    <template #header="{ titleId }">
      <header class="agent-download-head">
        <h2 :id="titleId">{{ t('gui.agent_programs.title') }}</h2>
        <Button variant="ghost" class="agent-download-close" :aria-label="t('gui.common.close')" data-testid="agent-download-close" @click="emit('close')"><SettingsIcon name="x" /></Button>
      </header>
    </template>
    <div class="agent-download" data-testid="agent-download">
      <div class="agent-download-pick">
        <Select v-model="target" :options="options" :disabled="!options.length" :aria-label="t('gui.agent_programs.platform_label')" data-testid="agent-download-target" />
        <Button variant="primary" :disabled="!target || downloading" data-testid="agent-download-start" @click="download">
          <SettingsIcon name="download" size="sm" />{{ t('gui.agent_programs.download') }}
        </Button>
      </div>
      <p v-if="listFailed" class="agent-download-note is-error" role="alert" data-testid="agent-download-load-failed">{{ t('gui.agent_programs.load_failed') }}</p>
      <p v-else-if="programs && !programs.length" class="agent-download-note" data-testid="agent-download-empty">{{ t('gui.agent_programs.empty') }}</p>
      <p v-if="runNote" class="agent-download-note" data-testid="agent-download-run-note">{{ runNote }}</p>
      <p v-if="downloadFailed" class="agent-download-note is-error" role="alert" data-testid="agent-download-failed">{{ t('gui.agent_programs.download_failed') }}</p>
    </div>
  </ModalShell>
</template>

<script setup lang="ts">
// The one "Agent program download" window, opened from the Agent screen and from the registration dialog.
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import Select from '@/components/ui/Select.vue'
import SettingsIcon from '../SettingsIcon.vue'
import { detectDevice, preferredTarget, programSize } from '../agentPrograms'
import { downloadAgentProgram, listAgentPrograms } from '../api'
import { saveBlob } from '../format'
import type { AgentProgram } from '../types'

const emit = defineEmits<{ close: [] }>()
const { t } = useI18n()

const programs = ref<AgentProgram[] | null>(null)
const target = ref('')
const listFailed = ref(false)
const downloading = ref(false)
const downloadFailed = ref(false)

const options = computed(() => (programs.value ?? []).map((program) => ({
  value: program.target,
  label: `${t(`gui.agent_programs.platform.${program.target.replace('-', '_')}`)} · ${programSize(program.size)}`,
})))

// The builds are not code-signed: how to get past the warning of the chosen system.
const runNote = computed(() => target.value.startsWith('windows-') ? t('gui.agent_programs.run_note.windows')
  : target.value.startsWith('darwin-') ? t('gui.agent_programs.run_note.darwin') : '')

watch(target, () => { downloadFailed.value = false })

async function load() {
  try {
    const list = await listAgentPrograms()
    if (!Array.isArray(list) || !list.every((p) => typeof p?.target === 'string' && typeof p.filename === 'string' && typeof p.size === 'number')) {
      throw new Error('bad response')
    }
    const device = await detectDevice()
    programs.value = list
    target.value = preferredTarget(list, device)
  } catch {
    listFailed.value = true
  }
}

async function download() {
  const program = programs.value?.find((p) => p.target === target.value)
  if (!program || downloading.value) return
  downloading.value = true
  downloadFailed.value = false
  try {
    saveBlob(program.filename, await downloadAgentProgram(program.target))
  } catch {
    downloadFailed.value = true
  } finally {
    downloading.value = false
  }
}

onMounted(() => { void load() })
</script>

<style scoped>
.agent-download-head { display: flex; align-items: center; gap: 10px; padding: 16px 20px 14px 24px; border-bottom: 1px solid var(--fg2-line); }
.agent-download-head h2 { flex: 1; min-width: 0; margin: 0; font-size: 16px; font-weight: 700; }
.agent-download-close { width: 32px; height: 32px; padding: 0; flex: none; }
.agent-download { display: grid; gap: 10px; padding: 18px 0 20px; }
.agent-download-pick { display: flex; gap: 8px; }
.agent-download-pick select { flex: 1; min-width: 0; }
.agent-download-pick button { flex: none; }
.agent-download-note { margin: 0; font-size: 12px; color: var(--fg2-muted); }
.agent-download-note.is-error { color: var(--fg2-status-danger-fg); }
@media (max-width: 480px) {
  .agent-download-pick { display: grid; }
}
</style>
