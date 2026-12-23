<template>
  <ModelessShell
    ref="shell"
    kind="document"
    :kind-color="FILE_REQUEST_COLORS[group.kind]"
    :open="!closed"
    :title="title"
    :initial-x="140"
    :initial-y="150"
    :initial-width="640"
    :initial-height="460"
    :min-width="340"
    :min-height="200"
    v-model:minimized="minimized"
    @close="emit('close')"
  >
    <section class="frw" data-test="frw" :data-request="request.id" :data-status="request.status" role="dialog" :aria-label="title">
      <div ref="bodyEl" class="frw-body">
        <div v-if="request.conflict && isWaiting(request)" class="frw-conflict" data-test="frw-conflict">
          <p class="frw-warn">{{ t(`${group.texts}.conflict.${request.conflict.caseOnly ? 'case_only' : 'exists'}`, { name: request.conflict.filename }) }}</p>
          <div class="frw-choice" role="radiogroup" :aria-label="t(`${group.texts}.conflict.choose`)">
            <label><input v-model="mode" type="radio" value="keep_both" :disabled="group.locked" data-test="frw-keep-both" /> {{ t(`${group.texts}.actions.keep_both`) }}</label>
            <label :class="{ 'is-disabled': request.conflict.caseOnly }">
              <input v-model="mode" type="radio" value="overwrite" :disabled="group.locked || request.conflict.caseOnly" data-test="frw-overwrite" />
              {{ t(`${group.texts}.actions.overwrite`) }}
            </label>
          </div>
          <p v-if="mode === 'overwrite'">{{ t(`${group.texts}.conflict.overwrite_hint`) }}</p>
        </div>
        <div class="frw-meta" data-test="frw-meta">
          <span>{{ ownerText }}</span>
          <span v-if="request.caseId">
            {{ request.attempt != null
              ? t(`${group.texts}.case_attempt`, { id: request.caseId, n: request.attempt })
              : t(`${group.texts}.case`, { id: request.caseId }) }}
          </span>
          <span>{{ formatFileSize(request.size) }}</span>
          <span v-if="request.providerName">{{ t(`${group.texts}.by_ai`, { name: request.providerName }) }}</span>
        </div>
        <p v-if="request.note" data-test="frw-note">{{ t(`${group.texts}.note`, { note: request.note }) }}</p>
        <p v-if="request.inReport && isWaiting(request)" class="frw-warn" data-test="frw-in-report">{{ t(`${group.texts}.in_report_warn`) }}</p>
        <p v-if="resultText" data-test="frw-result">{{ resultText }}</p>
        <p v-if="errorText" class="frw-error" role="alert" data-test="frw-error">{{ errorText }}</p>
        <section v-if="preview" data-test="frw-preview">
          <div class="frw-head">{{ t(`${group.texts}.actions.preview`) }}</div>
          <p v-if="preview.state === 'loading'" class="frw-muted">{{ t(`${group.texts}.preview.loading`) }}</p>
          <p v-else-if="preview.state === 'failed'" class="frw-error" data-test="frw-preview-failed">{{ t(`${group.texts}.preview.failed`) }}</p>
          <img v-else-if="preview.state === 'image'" class="frw-image" :src="preview.src" :alt="request.filename" data-test="frw-preview-image" />
          <template v-else-if="preview.state === 'text'">
            <!-- Text only, never rendered as HTML. -->
            <pre class="frw-text" data-test="frw-preview-text">{{ preview.text }}</pre>
            <p v-if="preview.truncated" class="frw-muted">{{ t(`${group.texts}.preview.truncated`) }}</p>
          </template>
          <p v-else class="frw-muted" data-test="frw-preview-binary">{{ t(`${group.texts}.preview.binary`) }}</p>
        </section>
      </div>
      <div v-if="downloadable || decidable" class="frw-foot">
        <Button v-if="downloadable" class="frw-download" size="sm" variant="ghost" data-test="frw-download" :disabled="downloading" @click="download">
          {{ t(`${group.texts}.actions.download`) }}
        </Button>
        <FileRequestDecision v-if="decidable" class="frw-decision" :group="group" place="detail" :requests="[request]" :approval="approval" />
      </div>
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
// One file request: what the server keeps about it, its preview, and the decision that needs a look at the file.
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../components/ui/Button.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import FileRequestDecision from './FileRequestDecision.vue'
import type { FileRequestGroup } from './fileRequestGroup'
import { FILE_REQUEST_COLORS, formatFileSize, hasFile, isRegistered, isWaiting, ownerName, statusKey } from './fileRequests'
import type { FileRequest, FileRequestApproval } from './types'
import { useShownWindow } from './useShownWindow'

const props = defineProps<{
  group: FileRequestGroup
  request: FileRequest
  /** Changes with every press that opens a request. */
  requestVersion: number
}>()

const emit = defineEmits<{ close: [] }>()

const { t } = useI18n()
const { shell, minimized, closed } = useShownWindow(() => props.requestVersion)

const title = computed(() => `${props.request.filename} · ${t(`${props.group.texts}.status.${statusKey(props.group.kind, props.request.status)}`)}`)
const ownerText = computed(() => {
  const name = ownerName(props.group.kind, props.request) ?? '—'
  return props.group.kind === 'evidence' ? t(`${props.group.texts}.card`, { name }) : t(`${props.group.texts}.target`, { title: name })
})

const SKIP_CODES = ['evidence_in_report', 'evidence_not_found']
const resultText = computed(() => {
  const { status, resultCode, decision, finalFilename, filename } = props.request
  if (props.group.kind === 'evidence') {
    return status === 'skipped' && resultCode && SKIP_CODES.includes(resultCode) ? t(`${props.group.texts}.skipped.${resultCode}`) : ''
  }
  if (status === 'approved') return t(`${props.group.texts}.result.${decision === 'overwrite' ? 'overwritten' : 'approved'}`, { name: finalFilename ?? filename })
  return status === 'expired' ? t(`${props.group.texts}.result.expired`) : ''
})

const decidable = computed(() => props.group.decidable && isWaiting(props.request))
const mode = ref<'keep_both' | 'overwrite'>('keep_both')
const approval = computed<FileRequestApproval | null>(() => {
  const { targetDocId, conflict } = props.request
  if (!targetDocId) return null
  const overwrite = mode.value === 'overwrite' && !!conflict && !conflict.caseOnly
  return { expectedDocId: targetDocId, conflict: overwrite ? 'overwrite' : 'keep_both', existingSha256: overwrite ? conflict.sha256 : null }
})
// Another file, or another file under the taken name: overwriting is chosen again.
watch([() => props.request.id, () => props.request.conflict?.sha256], () => { mode.value = 'keep_both' })

const downloadError = ref('')
const errorText = computed(() => {
  const problem = props.group.problem
  return problem?.requestId === props.request.id ? t(problem.text.key, problem.text.params ?? {}) : downloadError.value
})

type Preview =
  | { state: 'loading' | 'failed' | 'binary' }
  | { state: 'image'; src: string }
  | { state: 'text'; text: string; truncated: boolean }

const downloadable = computed(() => props.group.decidable && hasFile(props.group.kind, props.request))
/** Which file the request has now; null without one. An approved upload's is the attachment it became, no longer its staged copy. */
const fileSource = computed(() => {
  if (!downloadable.value) return null
  return isRegistered(props.request) ? `${props.request.finalDocId}/${props.request.finalFilename}` : 'request'
})
const loaded = shallowRef<Preview | null>(null)
const preview = computed(() => (downloadable.value ? loaded.value : null))
let previewed = 0
let objectUrl: string | null = null

function dropPreview(): void {
  previewed += 1
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  objectUrl = null
  loaded.value = null
}

async function loadPreview(): Promise<void> {
  dropPreview()
  const service = props.group.service()
  if (!service || !downloadable.value) return
  const own = previewed
  loaded.value = { state: 'loading' }
  let next: Preview
  let image: Blob | null = null
  try {
    const read = await service.preview(props.request)
    if (read.kind === 'image') {
      image = typeof read.image === 'string' ? null : read.image
      next = { state: 'image', src: typeof read.image === 'string' ? read.image : '' }
    } else {
      next = read.kind === 'text' ? { state: 'text', text: read.text, truncated: read.truncated } : { state: 'binary' }
    }
  } catch {
    next = { state: 'failed' }
  }
  // Another file is shown by now, or none, or the same one is read from elsewhere.
  if (own !== previewed) return
  if (image) {
    objectUrl = URL.createObjectURL(image)
    next = { state: 'image', src: objectUrl }
  }
  loaded.value = next
}

const bodyEl = ref<HTMLElement | null>(null)
watch([() => props.group.id, () => props.request.id], () => {
  downloadError.value = ''
  if (bodyEl.value) bodyEl.value.scrollTop = 0
})
watch([() => props.group.id, () => props.request.id, fileSource], () => void loadPreview(), { immediate: true })
watch(() => props.requestVersion, () => { if (loaded.value?.state === 'failed') void loadPreview() })
onBeforeUnmount(dropPreview)

const downloading = ref(false)

async function download(): Promise<void> {
  const service = props.group.service()
  if (!service || downloading.value) return
  const id = props.request.id
  downloading.value = true
  downloadError.value = ''
  try {
    const file = await service.download(props.request)
    const url = URL.createObjectURL(file.blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = file.name
    anchor.rel = 'noopener'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  } catch (error) {
    if (props.request.id === id) downloadError.value = t(`${props.group.texts}.errors.${service.refusalOf(error).code}`)
  } finally {
    downloading.value = false
  }
}
</script>

<style scoped>
.frw {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
  font-size: 12px;
}

.frw-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.frw-body > * {
  flex-shrink: 0;
}

.frw p {
  margin: 0;
  overflow-wrap: anywhere;
}

.frw-conflict {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.frw-choice {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
}

.frw-choice label {
  display: flex;
  align-items: center;
  gap: 6px;
}

.frw-choice input {
  margin: 0;
}

.frw-choice .is-disabled {
  opacity: 0.5;
}

.frw-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  color: var(--fg2-muted);
  overflow-wrap: anywhere;
}

.frw-warn {
  color: var(--fg2-status-warning-fg);
}

.frw-error {
  color: var(--fg2-status-danger-fg);
}

.frw-muted {
  color: var(--fg2-muted);
}

.frw-head {
  margin-bottom: 3px;
  color: var(--fg2-muted);
  font-size: 11px;
}

.frw-text {
  margin: 0;
  padding: 6px 8px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-bg);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 10.5px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.frw-image {
  max-width: 100%;
}

.frw-foot {
  flex: none;
  padding-top: 8px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  border-top: 1px solid var(--fg2-line);
}

.frw-decision {
  flex: 1 1 auto;
}

html[data-device]:not([data-device='desktop']) .frw-foot {
  min-height: 52px;
  gap: 16px 8px;
}

html[data-device]:not([data-device='desktop']) .frw-choice label {
  min-height: 44px;
}

html[data-device]:not([data-device='desktop']) .frw-download {
  position: relative;
}

html[data-device]:not([data-device='desktop']) .frw-download::after {
  content: '';
  position: absolute;
  inset: -9px -1px; /* 1px border: at least 44×44 */
}
</style>
