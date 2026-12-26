<template>
  <ModelessShell
    ref="shell"
    kind="document"
    :kind-color="FILE_REQUEST_COLORS[group.kind]"
    :open="!closed"
    :title="title"
    :initial-x="96"
    :initial-y="96"
    :initial-width="640"
    :initial-height="420"
    :min-width="340"
    :min-height="200"
    v-model:minimized="minimized"
    @close="emit('close')"
  >
    <section class="frl" data-test="frl" :data-group="group.id" role="dialog" :aria-label="title">
      <div v-if="group.decidable && (group.processing || group.question?.place === 'list' || group.pending.length > 1)" class="frl-tools">
        <span v-if="group.processing" data-test="frl-progress">{{ progress }}</span>
        <template v-else>
          <label class="frl-all">
            <input
              type="checkbox"
              data-test="frl-all"
              :checked="allSelected"
              :indeterminate.prop="group.selectedPending.length > 0 && !allSelected"
              :disabled="group.locked"
              @change="group.selectAll(isChecked($event))"
            />
            {{ t(`${group.texts}.bulk.select_all`) }}
          </label>
          <span v-if="excluded" class="frl-tag" data-test="frl-excluded">{{ t(`${group.texts}.bulk.excluded`, { n: excluded }) }}</span>
          <FileRequestDecision class="frl-decision" :group="group" place="list" :requests="group.scope" />
        </template>
      </div>
      <p v-if="group.messages.length" class="frl-message" role="status" data-test="frl-message">{{ message }}</p>
      <div ref="listEl" class="frl-list">
        <section v-for="section in sections" :key="section.key" data-test="frl-section">
          <div class="frl-head">
            <b data-test="frl-owner">{{ section.name ?? '—' }}</b>
            <span v-if="section.note" data-test="frl-note">{{ t(`${group.texts}.note`, { note: section.note }) }}</span>
          </div>
          <ul class="frl-rows">
            <li
              v-for="request in section.requests"
              :key="request.id"
              class="frl-row"
              :class="{ 'is-selected': request.id === selectedId }"
              data-test="frl-row"
              :data-request="request.id"
              :data-status="request.status"
              :aria-current="request.id === selectedId ? 'true' : undefined"
            >
              <label v-if="group.decidable && isWaiting(request) && group.pending.length > 1" class="frl-tick">
                <input
                  type="checkbox"
                  data-test="frl-select"
                  :checked="group.selected.includes(request.id)"
                  :disabled="group.locked"
                  :aria-label="t(`${group.texts}.bulk.select_one`, { name: request.filename })"
                  @change="group.select(request.id, isChecked($event))"
                />
              </label>
              <span v-else />
              <span class="frl-file">
                <button
                  v-if="isRegistered(request) && group.service()?.showFile"
                  type="button"
                  class="frl-name frl-name--link"
                  data-test="frl-name"
                  :title="t(`${group.texts}.open_in_window`, { name: request.finalFilename })"
                  @click="group.service()?.showFile?.(request)"
                >{{ request.filename }}</button>
                <span v-else class="frl-name" :class="{ 'is-gone': request.status === 'deleted' }" data-test="frl-name" :title="request.originalFilename ?? request.filename">{{ request.filename }}</span>
                <span v-if="isWaiting(request) && (request.conflict || request.inReport)" class="frl-tag" data-test="frl-tag">
                  {{ t(`${group.texts}.${request.conflict ? 'same_name' : 'in_report'}`) }}
                </span>
              </span>
              <span class="frl-case" data-test="frl-case">{{ request.caseId }}</span>
              <span class="frl-size" data-test="frl-size">{{ formatFileSize(request.size) }}</span>
              <span class="frl-buttons">
                <CommandIconButton
                  v-if="group.canDownload(request)"
                  icon="download"
                  :label="t(`${group.texts}.list.download_one`, { name: request.filename })"
                  :disabled="group.downloading.includes(request.id)"
                  data-test="frl-download"
                  @click="group.download(request)"
                />
                <CommandIconButton
                  icon="document"
                  :label="t(`${group.texts}.list.open_one`, { name: request.filename })"
                  data-test="frl-detail"
                  @click="emit('open-detail', request.id)"
                />
              </span>
              <span v-if="group.decidable && isWaiting(request)" class="frl-actions">
                <Button class="frl-btn" size="sm" variant="secondary" data-test="frl-reject" :disabled="group.locked" @click="group.decide('row', 'reject', [request])">
                  {{ t(`${group.texts}.actions.reject`) }}
                </Button>
                <Button
                  class="frl-btn"
                  size="sm"
                  :variant="group.kind === 'evidence' ? 'danger' : 'primary'"
                  data-test="frl-accept"
                  :disabled="group.locked || !canAccept(group.kind, request)"
                  :title="request.inReport ? t(`${group.texts}.in_report_hint`) : undefined"
                  @click="group.decide('row', 'accept', [request])"
                >
                  {{ t(`${group.texts}.actions.${decisionWord(group.kind, 'accept')}`) }}
                </Button>
              </span>
              <span v-else class="frl-status" :class="{ 'is-accepted': isAccepted(request) }" data-test="frl-status">
                {{ t(`${group.texts}.status.${statusKey(group.kind, request.status)}`) }}
              </span>
            </li>
          </ul>
        </section>
      </div>
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
// Every file request of one AI run and kind, by card or target.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../components/ui/Button.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import CommandIconButton from './CommandIconButton.vue'
import FileRequestDecision from './FileRequestDecision.vue'
import type { FileRequestGroup } from './fileRequestGroup'
import {
  canAccept, canAcceptInBulk, decisionWord, FILE_REQUEST_COLORS, fileRequestSections, formatFileSize, isAccepted, isRegistered, isWaiting, statusKey,
} from './fileRequests'
import { useShownWindow } from './useShownWindow'

const props = defineProps<{
  group: FileRequestGroup
  /** Changes with every press of a line's button. */
  requestVersion: number
  /** The request the detail window shows. */
  selectedId: string | null
}>()

const emit = defineEmits<{ close: []; 'open-detail': [requestId: string] }>()

const { t } = useI18n()
const { shell, minimized, closed } = useShownWindow(() => props.requestVersion)

const title = computed(() => t(`${props.group.texts}.list.title`, { n: props.group.requests.length }))
const sections = computed(() => fileRequestSections(props.group.kind, props.group.requests))
const allSelected = computed(() => props.group.selectedPending.length === props.group.pending.length)
const excluded = computed(() => props.group.scope.filter((request) => !canAcceptInBulk(props.group.kind, request)).length)
const message = computed(() => props.group.messages.map(({ key, params }) => t(key, params ?? {})).join(' · '))
const progress = computed(() => {
  const { kind, texts, processing, running } = props.group
  if (kind === 'attachment') return t(`${texts}.line.running`)
  const word = decisionWord(kind, processing ?? 'accept')
  return running ? t(`${texts}.bulk.progress_${word}`, { n: running.processed, total: running.total }) : t(`${texts}.line.running_${word}`)
})

const isChecked = (event: Event): boolean => (event.target as HTMLInputElement).checked

const listEl = ref<HTMLElement | null>(null)
watch(() => props.group.id, () => { if (listEl.value) listEl.value.scrollTop = 0 }, { flush: 'post' })
</script>

<style scoped>
.frl {
  container-type: inline-size;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
}

.frl-tools {
  flex: none;
  min-height: 28px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.frl-all {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.frl input {
  margin: 0;
}

.frl-decision {
  margin-left: auto;
}

.frl-message {
  flex: none;
  margin: 0;
  color: var(--fg2-status-warning-fg);
}

.frl-list {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.frl-head {
  padding: 8px 4px 6px;
  border-bottom: 1px solid var(--fg2-line);
  overflow-wrap: anywhere;
}

.frl-head b {
  display: block;
}

.frl-head span {
  color: var(--fg2-muted);
}

.frl-rows {
  margin: 0;
  padding: 0;
  list-style: none;
}

.frl-row {
  min-height: 36px;
  padding: 3px 4px;
  display: grid;
  grid-template-columns: 16px minmax(0, 1fr) max-content 56px 61px minmax(106px, max-content);
  align-items: center;
  gap: 8px;
  border-bottom: 1px solid var(--fg2-line);
}

.frl-row.is-selected {
  background: var(--fg2-selected, var(--fg2-status-info-bg));
}

.frl-tick {
  position: relative;
  display: inline-flex;
}

.frl-file {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.frl-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.frl-name.is-gone {
  color: var(--fg2-muted);
  text-decoration: line-through;
}

.frl-name--link {
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.frl-name--link:hover,
.frl-name--link:focus-visible {
  color: var(--fg2-blue);
  text-decoration: underline;
}

.frl-size {
  color: var(--fg2-muted);
  text-align: right;
}

/* Two buttons wide in every row, so the document buttons stay in one column. */
.frl-buttons {
  min-width: 61px;
  display: flex;
  justify-content: flex-end;
  gap: 5px;
}

.frl-tag {
  flex: none;
  padding: 0 6px;
  border: 1px solid var(--fg2-status-warning-border);
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-bg);
  color: var(--fg2-status-warning-fg);
  font-size: 11px;
  font-weight: 600;
}

.frl-actions {
  display: flex;
  justify-content: flex-end;
  gap: 5px;
}

.frl-btn {
  height: 24px;
  padding: 0 9px;
  font-size: 11px;
}

.frl-status {
  color: var(--fg2-muted);
  font-weight: 600;
  text-align: right;
}

.frl-status.is-accepted {
  color: var(--fg2-status-success-fg);
}

/* A narrow window leaves out the case and the size. */
@container (max-width: 479.98px) {
  .frl-row {
    grid-template-columns: 16px minmax(0, 1fr) max-content minmax(100px, max-content);
  }

  .frl-file {
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
  }

  .frl-name {
    max-width: 100%;
  }

  .frl-case,
  .frl-size {
    display: none;
  }
}

html[data-device]:not([data-device='desktop']) .frl-tools {
  min-height: 44px;
  row-gap: 16px;
}

html[data-device]:not([data-device='desktop']) .frl input {
  width: 16px;
  height: 16px;
}

/* Rows of 45px and wider gaps keep the 44px areas apart; the side padding keeps them inside the list box. */
html[data-device]:not([data-device='desktop']) .frl-row {
  min-height: 45px;
  padding-left: 14px;
  gap: 14px;
}

html[data-device]:not([data-device='desktop']) .frl-buttons {
  min-width: 72px;
  gap: 16px;
}

html[data-device]:not([data-device='desktop']) .frl-actions {
  gap: 8px;
}

html[data-device]:not([data-device='desktop']) .frl-btn,
html[data-device]:not([data-device='desktop']) .frl-name--link {
  position: relative;
}

html[data-device]:not([data-device='desktop']) .frl-btn {
  min-width: 44px;
}

html[data-device]:not([data-device='desktop']) .frl-name--link {
  min-height: 44px;
}

html[data-device]:not([data-device='desktop']) .frl-btn::after {
  content: '';
  position: absolute;
  inset: -11px -1px; /* 1px border: at least 44×44 */
}

html[data-device]:not([data-device='desktop']) .frl-tick::after,
html[data-device]:not([data-device='desktop']) .frl-all::after {
  content: '';
  position: absolute;
  inset: -14px;
}

html[data-device]:not([data-device='desktop']) .frl-all {
  min-height: 20px; /* the title bar cuts the area 12px above the label: 12 + 20 + 14 = 46px */
  margin-left: 14px;
}
</style>
