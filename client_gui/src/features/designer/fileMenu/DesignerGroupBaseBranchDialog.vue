<template>
  <!-- The Group's base branch: the frame and structure of FlowBaseBranchDialog (header + ✕, 「현재」, 「변경」, actions). -->
  <ModalShell :open="open" size="md" surface-class="group-base-dialog" @close="emit('close')">
    <template #header="{ titleId }">
      <div class="gbd-head">
        <h2 :id="titleId" class="gbd-title">{{ t('gui.group_base.title') }}</h2>
        <button type="button" class="gbd-close" :aria-label="t('gui.designer.file_menu.close')"
          :title="t('gui.designer.file_menu.close')" data-test="group-base-close" @click="emit('close')">
          <svg width="19" height="19" viewBox="0 0 20 20" fill="none" aria-hidden="true">
            <path d="M5 5l10 10M15 5L5 15" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
          </svg>
        </button>
      </div>
    </template>

    <div data-test="group-base" :data-state="state" class="gbd-form">
      <div class="gbd-field">
        <span class="gbd-label">{{ t('gui.group_base.current') }}</span>
        <div class="gbd-current" :aria-busy="state === 'loading' || undefined">
          <svg class="gbd-branch-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
            <circle cx="5.5" cy="4.5" r="2" stroke="currentColor" stroke-width="1.5" />
            <circle cx="5.5" cy="15.5" r="2" stroke="currentColor" stroke-width="1.5" />
            <circle cx="15" cy="8" r="2" stroke="currentColor" stroke-width="1.5" />
            <path d="M5.5 6.5v7M13 8h-3.2C7.5 8 5.5 10 5.5 12.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
          </svg>
          <span class="gbd-value" :class="{ 'is-dim': !current }" :title="currentText" data-test="group-base-current">{{ currentText }}</span>
          <span v-if="state === 'loading'" class="gbd-spinner" role="status" :aria-label="t('gui.common.loading')" />
          <button v-else type="button" class="gbd-retry" :disabled="submitting"
            :aria-label="t('gui.common.refresh')" :title="t('gui.common.refresh')"
            data-test="group-base-retry" @click="load()">
            <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <path d="M15.8 6.8A6.2 6.2 0 1 0 16 12M16 3v4.5h-4.5" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </button>
        </div>
      </div>

      <div v-if="state === 'editable'" class="gbd-field">
        <label class="gbd-label" for="group-base-choice">{{ t('gui.group_base.change') }}</label>
        <BranchSelect id="group-base-choice" v-model="selected" class="gbd-choice" :options="options"
          :label="t('gui.group_base.change')" :placeholder="t('gui.flow_base.select')" :disabled="submitting"
          data-test="group-base-choice" />
      </div>

      <p v-if="message" role="status" class="gbd-message" :class="{ 'is-error': message.error }" data-test="group-base-message">{{ message.text }}</p>
    </div>

    <template #footer>
      <div class="gbd-actions">
        <Button variant="secondary" data-test="group-base-cancel" @click="emit('close')">{{ t('gui.common.cancel') }}</Button>
        <Button v-if="state === 'editable'" variant="primary" :disabled="!canSave" :loading="submitting" data-test="group-base-save" @click="save">{{ t('gui.common.save') }}</Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import ModalShell from '../../../components/ui/ModalShell.vue'
import Button from '../../../components/ui/Button.vue'
import BranchSelect from './BranchSelect.vue'

const props = defineProps<{
  open: boolean
  projectId: string | null
  /** The Group's tree node id (`module:<project>:<key>`). */
  groupId: string | null
  /** Asked right before the save: false (the Group is gone by now) sends nothing. */
  stillValid?: () => boolean
}>()
const emit = defineEmits<{ close: []; saved: [] }>()
const { t } = useI18n()
const store = useProjectStore()
const { user, status: userStatus } = useCurrentUser()

const state = ref<'loading' | 'editable' | 'readonly' | 'error'>('loading')
/** The stored branch; null = not set. Only meaningful once the read answered. */
const current = ref<string | null>(null)
const moduleName = ref('')
/** null = nothing chosen yet, '' = 「지정 안 함」. */
const selected = ref<string | null>(null)
const branches = ref<readonly { name: string; isProjectBase: boolean }[]>([])
// `key` is one of the app's own lines, `raw` is the server's words as it sent them.
const failure = ref<{ key: string; error: boolean } | { raw: string } | null>(null)
const submitting = ref(false)
let generation = 0

const message = computed(() => {
  const now = failure.value
  if (!now) return null
  return 'raw' in now ? { text: now.raw, error: true } : { text: t(now.key), error: now.error }
})
const currentText = computed(() => {
  if (state.value === 'loading') return t('gui.common.loading')
  if (state.value === 'error') return '—'
  return current.value ?? t('gui.group_base.unset')
})
const options = computed(() => [
  { value: '', label: t('gui.group_base.unset') },
  ...branches.value.map((branch) => ({
    value: branch.name, label: branch.name,
    ...(branch.isProjectBase ? { tag: t('gui.group_base.project_default') } : {}),
  })),
])
const canSave = computed(() => state.value === 'editable' && !submitting.value && selected.value !== null
  && selected.value !== (current.value ?? '') && options.value.some((option) => option.value === selected.value))

const statusOf = (error: unknown) => (error as { status?: number } | null)?.status

async function load() {
  const seq = ++generation
  const pid = props.projectId, gid = props.groupId
  current.value = null
  moduleName.value = ''
  selected.value = null
  branches.value = []
  failure.value = null
  submitting.value = false
  state.value = 'loading'
  if (!props.open || !pid || !gid) return
  try {
    // A fresh tree read: the Group node carries the stored branch.
    const nodes = await store.fetchGroupTree(pid, { force: true, includeArchived: true })
    if (seq !== generation) return
    const node = nodes.find((candidate) => candidate.kind === 'module' && candidate.id === gid)
    if (!node) throw new Error('Group not found')
    current.value = node.workBaseRef ?? null
    moduleName.value = node.label
  } catch (error) {
    if (seq !== generation) return
    state.value = 'error'
    failure.value = { key: statusOf(error) === 403 ? 'gui.flow_base.read_denied' : 'gui.flow_base.read_failed', error: true }
    return
  }
  try {
    const candidates = await store.loadWorkBaseOptions(pid, { force: true })
    if (seq !== generation) return
    if (!candidates.gitEnabled) {
      state.value = 'readonly'
      failure.value = { key: 'gui.flow_base.git_disabled', error: false }
      return
    }
    branches.value = candidates.branches.filter((branch) => !branch.remoteOnly)
    state.value = 'editable'
  } catch (error) {
    if (seq !== generation) return
    state.value = 'readonly'
    failure.value = { key: statusOf(error) === 403 ? 'gui.flow_base.options_denied' : 'gui.flow_base.options_failed', error: true }
  }
}

async function save() {
  const pid = props.projectId
  if (!canSave.value || !pid || selected.value === null) return
  if (props.stillValid && !props.stillValid()) {
    state.value = 'readonly'
    failure.value = { key: 'gui.flow_base.save_failed', error: true }
    return
  }
  const seq = generation
  submitting.value = true
  failure.value = null
  try {
    await store.saveGroupWorkBase(pid, moduleName.value, selected.value || null)
    if (seq !== generation) return
    emit('saved')
    emit('close')
  } catch (error) {
    // The window stays, with the choice, and says what the server said.
    if (seq !== generation) return
    const sent = error instanceof Error ? error.message.trim() : ''
    failure.value = sent ? { raw: sent } : { key: 'gui.flow_base.save_failed', error: true }
  } finally {
    if (seq === generation) submitting.value = false
  }
}

watch([() => props.open, () => props.projectId, () => props.groupId, user, userStatus], () => {
  void load()
}, { immediate: true, deep: true, flush: 'sync' })
onBeforeUnmount(() => { generation += 1 })
</script>

<style scoped>
/* The same surface as FlowBaseBranchDialog. ModalShell draws it, so these selectors are global. */
:global(.group-base-dialog.ui-modal-surface) {
  max-width: 480px;
  background: var(--fg2-theme-panel, linear-gradient(150deg, #132238 0%, #101d30 53%, #101b2c 100%));
  border: 1px solid var(--fg2-theme-line-strong, rgba(143, 169, 203, .21));
  border-radius: var(--fg2-theme-r-box, 15px);
  box-shadow: 0 28px 80px rgba(0, 0, 0, .32), 0 4px 16px rgba(0, 0, 0, .2), inset 0 1px rgba(255, 255, 255, .035);
  color: var(--fg2-text, #ecf3fb);
}
:global(.group-base-dialog > .ui-modal-body) { padding: 0 29px; }
@media (max-width: 500px) {
  :global(.group-base-dialog > .ui-modal-body) { padding: 0 20px; }
}
.gbd-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 27px 29px 25px;
}
.gbd-title {
  margin: 0;
  font-size: var(--fg2-theme-fs-title, 17px);
  line-height: 24px;
  font-weight: 670;
  letter-spacing: -.5px;
}
.gbd-close, .gbd-retry {
  display: inline-grid;
  place-items: center;
  flex: none;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--fg2-theme-muted, #8fa4bb);
  cursor: pointer;
}
.gbd-close { width: 30px; height: 30px; margin: -3px -7px -3px 0; border-radius: 8px; }
.gbd-close:hover, .gbd-retry:hover:not(:disabled) { background: var(--fg2-hover, rgba(255, 255, 255, .07)); color: var(--fg2-theme-text, #e8f2ff); }
.gbd-close:focus-visible, .gbd-retry:focus-visible { outline: 2px solid var(--fg2-focus, #77aaff); outline-offset: 2px; }
.gbd-form { display: grid; gap: 20px; }
.gbd-field { min-width: 0; }
.gbd-label {
  display: block;
  margin: 0 0 8px;
  font-size: 12px;
  line-height: 16px;
  font-weight: 570;
  color: var(--fg2-theme-muted, #a6b9cd);
}
.gbd-current {
  position: relative;
  display: flex;
  align-items: center;
  height: 43px;
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, #2b4058);
  border-radius: var(--fg2-theme-r, 9px);
  background: var(--fg2-field, rgba(7, 17, 31, .32));
}
.gbd-branch-icon { position: absolute; left: 13px; width: 15px; height: 15px; color: var(--fg2-theme-muted, #7b9ac1); }
.gbd-value {
  flex: 1;
  min-width: 0;
  padding: 0 44px 0 36px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-size: 13px;
  font-weight: 500;
}
.gbd-value.is-dim { color: var(--fg2-theme-muted, #8fa4bb); }
.gbd-choice :deep(.branch-select-trigger) { height: 43px; border-radius: var(--fg2-theme-r, 9px); }
.gbd-spinner {
  position: absolute;
  right: 14px;
  width: 14px;
  height: 14px;
  box-sizing: border-box;
  border: 1.8px solid var(--fg2-theme-line-strong, rgba(160, 185, 220, .2));
  border-top-color: var(--fg2-accent, #8bb5ef);
  border-radius: 50%;
  animation: gbd-spin .8s linear infinite;
}
@keyframes gbd-spin { to { transform: rotate(360deg); } }
.gbd-retry { position: absolute; right: 6px; width: 31px; height: 31px; border-radius: var(--fg2-theme-r, 7px); color: var(--fg2-theme-text-2, #a7bcd3); }
.gbd-retry svg { width: 16px; height: 16px; }
.gbd-retry:disabled { cursor: default; opacity: .43; }
.gbd-message { margin: -8px 0 0; color: var(--fg2-theme-muted, #8fa4bb); font-size: var(--fg2-theme-fs-sub, 11.5px); line-height: 16px; overflow-wrap: anywhere; }
.gbd-message.is-error { color: var(--fg2-theme-danger, #e0a6a1); }
.gbd-actions { display: flex; justify-content: flex-end; gap: 9px; padding: 28px 29px 24px; }
.gbd-actions :deep(.ui-btn) { height: 37px; padding: 0 17px; border-radius: 8px; font-size: var(--fg2-theme-fs-body, 12.5px); font-weight: 620; }
.gbd-actions :deep(.ui-btn--secondary) { background: transparent; border-color: var(--fg2-theme-line-strong, #36506b); color: var(--fg2-theme-text-2, #c2d0df); }
.gbd-actions :deep(.ui-btn--secondary:hover) { background: var(--fg2-hover, rgba(255, 255, 255, .05)); border-color: var(--fg2-field-line, #506985); }
.gbd-actions :deep(.ui-btn--primary) { min-width: 74px; background: var(--fg2-accent, linear-gradient(#508ff0, #3373d7)); border-color: var(--fg2-accent, #548fe9); color: var(--fg2-on-blue, #fff); box-shadow: inset 0 1px rgba(255, 255, 255, .15); }
.gbd-actions :deep(.ui-btn--primary:hover:not(:disabled)) { background: var(--fg2-accent, linear-gradient(#69a0f7, #4783e6)); filter: none; }
.gbd-actions :deep(.ui-btn--primary:disabled) { opacity: .43; box-shadow: none; }
@media (max-width: 500px) {
  .gbd-head { padding: 23px 20px 21px; }
  .gbd-form { gap: 17px; }
  .gbd-actions { padding: 28px 20px 21px; }
}
@media (prefers-reduced-motion: reduce) {
  .gbd-spinner { animation: none; }
  .gbd-close, .gbd-actions :deep(.ui-btn) { transition: none; }
}
</style>
