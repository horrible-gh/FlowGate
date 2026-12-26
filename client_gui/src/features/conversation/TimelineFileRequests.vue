<template>
  <!-- The file requests of one AI run and kind as one line, and the decision they wait for under it. -->
  <div class="tfr" :class="[`tfr--${group.kind}`, `tfr--${group.phase}`]" data-test="tl-file-requests" :data-kind="group.kind" :data-state="group.phase">
    <div class="tfr-line">
      <span class="tfr-icon"><LineIcon class="tfr-svg" :name="group.kind === 'evidence' ? 'trash' : 'paperclip'" /></span>
      <span class="tfr-text" data-test="tl-file-requests-text">{{ lineText }}</span>
      <span v-for="tag in tags" :key="tag.name" class="tfr-tag" :class="{ 'tfr-tag--failed': tag.name === 'failed' }" data-test="tl-file-requests-tag">
        {{ t(`${group.texts}.tag.${tag.name}`, { n: tag.n }) }}
      </span>
      <span class="tfr-buttons">
        <CommandIconButton
          v-if="only && group.canDownload(only)"
          class="tfr-button"
          icon="download"
          :label="t(`${group.texts}.list.download_one`, { name: only.filename })"
          :disabled="group.downloading.includes(only.id)"
          data-test="tl-file-requests-download"
          @click="group.download(only)"
        />
        <CommandIconButton
          class="tfr-button"
          icon="document"
          :label="t(`${group.texts}.list.open`)"
          aria-haspopup="dialog"
          data-test="tl-file-requests-open"
          @click="emit('open-list')"
        />
      </span>
    </div>
    <div v-if="group.phase === 'waiting'" class="tfr-approval" data-test="tl-file-requests-approval">
      <span v-if="single" class="tfr-name" data-test="tl-file-requests-name">{{ single.filename }}</span>
      <span v-if="note" class="tfr-memo" data-test="tl-file-requests-note">{{ t(`${group.texts}.note`, { note }) }}</span>
      <span v-if="single?.inReport" class="tfr-warn" data-test="tl-file-requests-warning">{{ t(`${group.texts}.in_report_warn`) }}</span>
      <span v-else-if="warning" class="tfr-tag tfr-tag--warning" data-test="tl-file-requests-warning">{{ warning }}</span>
      <FileRequestDecision v-if="group.decidable" :group="group" place="line" :requests="group.pending" />
    </div>
    <p v-if="group.messages.length" class="tfr-message" role="status" data-test="tl-file-requests-message">{{ message }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import LineIcon from '../../components/ui/LineIcon.vue'
import CommandIconButton from './CommandIconButton.vue'
import FileRequestDecision from './FileRequestDecision.vue'
import type { FileRequestGroup } from './fileRequestGroup'
import { canAcceptInBulk, decisionWord, sharedNote } from './fileRequests'

const props = defineProps<{ group: FileRequestGroup }>()
const emit = defineEmits<{ 'open-list': [] }>()

const { t } = useI18n()

const lineText = computed(() => {
  const { kind, texts, phase, pending, counts, processing, running } = props.group
  if (phase === 'waiting') return t(`${texts}.line.waiting`, { n: pending.length })
  if (phase === 'done') return t(`${texts}.line.done`, { n: counts.accepted })
  if (kind === 'attachment') return t(`${texts}.line.running`)
  const word = decisionWord(kind, processing ?? 'accept')
  return running ? t(`${texts}.line.progress_${word}`, { n: running.processed, total: running.total }) : t(`${texts}.line.running_${word}`)
})

const tags = computed(() => {
  if (props.group.phase !== 'done') return []
  return (['rejected', 'skipped', 'expired', 'failed'] as const)
    .map((name) => ({ name, n: props.group.counts[name] }))
    .filter(({ n }) => n > 0)
})

/** The request of a run that made no other: its file is downloaded from the line. */
const only = computed(() => (props.group.requests.length === 1 ? props.group.requests[0]! : null))
const single = computed(() => (props.group.pending.length === 1 ? props.group.pending[0]! : null))
const note = computed(() => sharedNote(props.group.pending))
const warning = computed(() => {
  const { kind, texts, pending } = props.group
  if (single.value) return single.value.conflict ? t(`${texts}.same_name`) : ''
  const excluded = pending.filter((request) => !canAcceptInBulk(kind, request)).length
  return excluded ? t(`${texts}.bulk.excluded`, { n: excluded }) : ''
})
const message = computed(() => props.group.messages.map(({ key, params }) => t(key, params ?? {})).join(' · '))
</script>

<style scoped>
.tfr {
  margin: 0 4px;
  border: 1px solid var(--tfr-border);
  border-left: 4px solid var(--tfr-fg);
  border-radius: var(--fg2-control-radius);
  background: var(--tfr-bg);
  color: var(--fg2-text);
  font-size: 12px;
}

.tfr--evidence {
  --tfr-fg: var(--fg2-status-danger-fg);
  --tfr-border: var(--fg2-status-danger-border);
  --tfr-bg: var(--fg2-status-danger-bg);
}

.tfr--attachment {
  --tfr-fg: var(--fg2-status-info-fg);
  --tfr-border: var(--fg2-status-info-border);
  --tfr-bg: var(--fg2-status-info-bg);
}

.tfr-line {
  min-height: 34px;
  padding: 2px 5px 2px 10px;
  display: flex;
  align-items: center;
  gap: 7px;
}

.tfr-icon {
  flex: none;
  width: 20px;
  height: 20px;
  display: grid;
  place-items: center;
  border: 1px solid var(--tfr-fg);
  border-radius: var(--fg2-theme-r, 6px);
  color: var(--tfr-fg);
}

.tfr-svg {
  width: 12px;
  height: 12px;
}

.tfr-text {
  min-width: 0;
  color: var(--tfr-fg);
  font-weight: 700;
}

.tfr-tag {
  flex: none;
  align-self: center;
  padding: 0 6px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-bg);
  color: var(--fg2-text);
  font-size: 11px;
  font-weight: 600;
}

.tfr-tag--failed {
  border-color: var(--fg2-status-danger-border);
  color: var(--fg2-status-danger-fg);
}

.tfr-tag--warning {
  align-self: flex-start;
  border-color: var(--fg2-status-warning-border);
  color: var(--fg2-status-warning-fg);
}

.tfr-buttons {
  flex: none;
  margin-left: auto;
  display: flex;
  gap: 5px;
}

.tfr--running .tfr-icon {
  background: var(--tfr-fg);
  color: var(--fg2-bg);
  animation: tfr-blink 1.4s infinite ease-in-out;
}

@keyframes tfr-blink {
  50% { opacity: 0.4; }
}

@media (prefers-reduced-motion: reduce) {
  .tfr--running .tfr-icon { animation: none; }
}

/* Waiting: a deep head with light text. */
.tfr--waiting.tfr--evidence {
  --tfr-head: #7a2637;
  --tfr-head-fg: var(--fg2-theme-text, #ffeef0);
  --tfr-head-icon: var(--fg2-theme-danger, #ffd3d9);
  --tfr-head-icon-border: rgba(255, 238, 240, 0.35);
  border-color: var(--fg2-theme-danger-line, #a8485a);
}

.tfr--waiting.tfr--attachment {
  --tfr-head: var(--fg2-selected, #1c4a87);
  --tfr-head-fg: var(--fg2-theme-text, #eaf3ff);
  --tfr-head-icon: var(--fg2-theme-text, #cfe3ff);
  --tfr-head-icon-border: rgba(234, 243, 255, 0.35);
  border-color: var(--fg2-theme-info-line, #2f66ad);
}

.tfr--waiting .tfr-line {
  border-radius: var(--fg2-theme-r, 4px) var(--fg2-theme-r, 7px) 0 0;
  background: var(--tfr-head);
}

.tfr--waiting .tfr-text {
  color: var(--tfr-head-fg);
}

.tfr--waiting .tfr-icon {
  border-color: var(--tfr-head-icon-border);
  background: var(--fg2-bg);
  color: var(--tfr-head-icon);
}

.tfr--waiting .tfr-button {
  background: var(--fg2-bg);
}

.tfr-approval {
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tfr-name {
  font-weight: 600;
  overflow-wrap: anywhere;
}

.tfr-memo {
  color: var(--fg2-control-fg);
  overflow-wrap: anywhere;
}

.tfr-warn {
  color: var(--fg2-status-warning-fg);
}

.tfr-message {
  margin: 0;
  padding: 0 10px 8px;
  color: var(--fg2-status-warning-fg);
}

/* Keeps the 44px areas of the two buttons apart. */
html[data-device]:not([data-device='desktop']) .tfr-buttons {
  gap: 16px;
}

html[data-device]:not([data-device='desktop']) .tfr-approval {
  padding-bottom: 12px;
}
</style>
