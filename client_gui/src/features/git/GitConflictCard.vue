<template>
  <section class="gx-card" :class="{ danger: !(unsupported && graphMerge) }" data-test="git-conflict-card">
    <div class="gx-title">
      {{ t('gui.git.conflict.title_target', { target }) }}
    </div>
    <!-- (mockup v7 item 3): a card result's merge conflict is no dead end here — it is handled in the
         card; [Go to card] opens that card's 'Merge · Conflict' tab. No resolve action is offered in this panel. -->
    <div v-if="unsupported && graphMerge" class="gx-card-handled" data-test="git-conflict-card-handled">
      <b>{{ t('gui.git.conflict.card_handled') }}</b>
      <!-- a phone / tablet has no Designer centre to open the card in, so no [카드로 이동] here; the note says where it is handled. -->
      <span v-if="isDesktop">{{ t('gui.git.conflict.card_handled_desc') }}</span>
      <span v-else data-test="git-conflict-card-handled-mobile">{{ mobileText('card_handled_mobile') }}</span>
      <div v-if="isDesktop" class="gx-card-handled-btns">
        <button type="button" class="gx-card-handled-go" data-test="git-conflict-open-card" @click="openCard">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14 M13 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>{{ t('gui.git.conflict.open_card') }}
        </button>
      </div>
    </div>
    <p v-else-if="unsupported" class="gx-desc" data-test="git-conflict-unsupported">{{ t('gui.git.conflict.unsupported') }}</p>
    <template v-else>
      <!-- (task 7): the numbers are the server's record (`resolved_paths`), not the files that
           merely show no marker (a file the resolver was refused on lost its markers but is not resolved). -->
      <p v-if="files && files.length" class="gx-desc" data-test="git-conflict-count">
        {{ t('gui.git.conflict.count', { open: openCount, done: files.length - openCount }) }}
      </p>
      <!-- (card B): files the resolution was submitted with besides the session's own (a file main moved). -->
      <div v-if="companions.length" class="gx-companions" data-test="git-conflict-companions">
        <div class="gx-kicker">{{ t('gui.git.conflict.companions') }}</div>
        <p v-for="item in companions" :key="item.path" class="gx-desc" data-test="git-conflict-companion">
          {{ item.sourcePath ? t('gui.git.conflict.companion_item', { path: item.path, source: item.sourcePath }) : item.path }}
        </p>
      </div>
      <div v-if="files && files.length" class="gx-files">
        <GitFileRow
          v-for="file in preview"
          :key="file.path"
          :path="file.path"
          :letter="file.resolved ? 'M' : 'C'"
          @select="openResolver(file.path)"
        />
        <button
          v-if="files.length > preview.length"
          type="button"
          class="gx-files-more"
          data-test="git-conflict-more"
          @click="openResolver(null)"
        >
          {{ t('gui.git.files_more', { n: files.length - preview.length }) }}
        </button>
      </div>
      <p v-if="outcome && !failedAttempt" class="gx-reason" data-test="git-conflict-ai-outcome">{{ outcomeText }}</p>
      <!-- the server's record of the last AI attempt that failed (it ended with conflicts left),
           with the reason of the refusal and the lines it had lost. Unlike the line above it is still here after a
           tab switch or a reload, so "did it fail or is it still working" is never a guess. -->
      <!-- Show a user cancellation as a muted status line without an error alert. -->
      <p v-if="aiStopped" class="gx-reason gx-ai-stopped" data-test="git-conflict-ai-stopped">{{ t('gui.git.conflict.ai_stopped') }}</p>
      <div v-else-if="failedAttempt" class="gx-reason gx-ai-failed" role="alert" data-test="git-conflict-ai-failed">
        <b>{{ t('gui.git.conflict.ai_failed', { why: failedWhy }) }}</b>
        <span v-if="failedAttempt.path" data-test="git-conflict-ai-failed-path">{{ failedAttempt.path }}</span>
        <code v-for="line in failedAttempt.lines" :key="line">{{ line }}</code>
        <span>{{ t('gui.git.conflict.ai_failed_next') }}</span>
      </div>
      <div class="gx-actions">
        <div class="gx-ai-pick">
          <button
            ref="pickButton"
            type="button"
            class="gx-btn ai"
            :disabled="!actionable"
            :aria-expanded="pickerOpen ? 'true' : 'false'"
            aria-haspopup="dialog"
            :title="outcome && !aiStopped ? t('gui.git.conflict.ai_other') : t('gui.git.conflict.ai')"
            :aria-label="outcome && !aiStopped ? t('gui.git.conflict.ai_other') : t('gui.git.conflict.ai')"
            data-test="git-conflict-ai"
            @click="togglePicker"
          >
            ✦ {{ (outcome || failedAttempt) && !aiStopped ? t('gui.git.conflict.ai_other') : t('gui.git.conflict.ai') }} ▾
          </button>
          <div v-if="pickerOpen" ref="picker" class="gx-popover" :style="pickerShift" role="dialog" :aria-label="t('gui.git.conflict.ai_pick')" data-test="git-conflict-ai-picker">
            <div class="gx-kicker">{{ t('gui.git.conflict.ai_pick') }}</div>
            <input v-if="providers.length > 8" v-model="providerSearch" class="gx-input" type="search" :aria-label="t('gui.git.conflict.ai_pick')" :placeholder="t('gui.git.conflict.ai_pick')" />
            <div v-if="providers.length" class="gx-pick-list" style="max-height:240px;overflow:auto">
              <label v-for="provider in filteredProviders" :key="provider.id" class="gx-pick-item" :data-selected="picked === provider.id">
                <input v-model="picked" type="radio" name="gx-conflict-ai" :value="provider.id" />
                <span>{{ provider.name }}</span>
                <small v-if="provider.id === session.defaultProviderId.value">{{ t('gui.git.conflict.ai_default') }}</small>
              </label>
            </div>
            <p v-else class="gx-reason">{{ session.state.providers ? t('gui.git.conflict.ai_none') : t('gui.git.conflict.ai_loading') }}</p>
            <div class="gx-actions">
              <button type="button" class="gx-btn primary" :disabled="!actionable || (providers.length > 0 && !picked)" data-test="git-conflict-ai-start" @click="start">
                {{ t('gui.git.conflict.ai_start') }}
              </button>
              <button type="button" class="gx-btn ghost" @click="closePicker">{{ t('gui.git.conflict.ai_close') }}</button>
            </div>
          </div>
        </div>
        <button type="button" class="gx-btn" :disabled="!actionable" :title="manualLabel" :aria-label="manualLabel" data-test="git-conflict-manual" @click="openResolver(null)">
          {{ manualLabel }}
        </button>
        <button v-if="isDesktop" type="button" class="gx-btn ghost" :disabled="!actionable" :title="t('gui.git.conflict.abort_hint')" :aria-label="t('gui.git.conflict.abort')" data-test="git-conflict-abort" @click="askAbort">
          {{ t('gui.git.conflict.abort_short') }}
        </button>
        <button v-if="canRebuild" type="button" class="gx-btn" :disabled="!actionable || !!worktree?.state.busy" :title="rebuildLabel" :aria-label="rebuildLabel" data-test="git-conflict-reconstruct" @click="rebuild">⟳</button>
        <!-- (task 3): the way out when git refuses the abort — administrators only, and only then. -->
        <button v-if="canForce" type="button" class="gx-btn danger" :disabled="!actionable" data-test="git-conflict-force" @click="askForceCleanup()">
          {{ t('gui.git.conflict.force_cleanup') }}
        </button>
      </div>
      <!-- (task 2): git's own reason and what to do next, not `git_error` alone. Shown from the
           session's record; a refusal just answered is the notice line below (the same text), so it is not said twice. -->
      <div v-if="failureShown" class="gx-reason gx-abort-failure" data-test="git-conflict-abort-failure">
        <span>{{ t('gui.git.conflict.abort_failure') }}</span>
        <code data-test="git-conflict-abort-reason">{{ abortFailure!.reason }}</code>
        <span data-test="git-conflict-abort-next">{{ t(isAdmin ? 'gui.git.conflict.abort_failure_admin' : 'gui.git.conflict.abort_failure_user') }}</span>
      </div>
      <p v-if="blockedText" class="gx-reason" data-test="git-conflict-blocked">{{ blockedText }}</p>
      <GitReapproveBlock v-if="isDesktop" :blocked-text="blockedText" />
    </template>
    <p v-if="noticeText && noticeText !== blockedText" class="gx-notice" data-test="git-notice">{{ noticeText }}</p>
  </section>
</template>

<script lang="ts">
const dismissedPickers = new Set<string>()
</script>

<script setup lang="ts">
// merge conflict card. `unsupported` is the TR-revert (or
// unknown) conflict this screen does not process: title and one line, no buttons (§3.7).
// the one place a conflict is worked on: file states, a file
// opens the direct resolver, [AI Resolve ▾] picks the AI right under the button before it starts,
// an AI run that ended with conflicts left offers [Use another AI ▾] / [Resolve manually], and
// the §B re-approval path sits below when a held approval is parked on this conflict.
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { GIT_WORKTREE_CONTEXT } from './gitWorktreeSession'
import { useI18n } from 'vue-i18n'
import { useDevice } from '@/core/device'
import { zoomOf } from '@/core/display/fontScale'
import { designerHidden } from '@/core/overlay/panes'
import GitFileRow from './GitFileRow.vue'
import GitReapproveBlock from './GitReapproveBlock.vue'
import { useAbortMergeConfirm } from './abortMerge'
import { FILE_PREVIEW, useGitPanel } from './gitSession'
import { isResolving, lastProvider, priorProvider } from './gitSessionModel'

defineProps<{ unsupported?: boolean }>()
const { t } = useI18n()
const ctx = useGitPanel()
const session = ctx.session
const worktree = inject(GIT_WORKTREE_CONTEXT, null)?.worktree
const rebuildLabel = computed(() => t('gui.git.header.reconstruct'))
// A phone or tablet only reads the conflict ([내용 보기]) and hands it to the AI; fixing it by hand, aborting the merge,
// rebuilding the work tree, the administrator's forced clean-up, re-approval and the card's merge tab stay on the PC screen.
const { isDesktop } = useDevice()
const manualLabel = computed(() => t(isDesktop.value ? 'gui.git.conflict.manual' : 'gui.mobile.git.view_content'))
const mobileText = (key: string) => t(`gui.mobile.git.${key}`)
const canRebuild = computed(() => isDesktop.value && !!worktree && !session.pendingRow.value?.finalApprovalBound && !graphMerge.value)
function rebuild(): void {
  const held = worktree?.ticket()
  const mergeId = session.pendingRow.value?.mergeId
  ctx.confirm({
    title: rebuildLabel.value,
    message: t('gui.git.header.reconstruct_message'),
    confirmLabel: t('gui.git.header.reconstruct'),
    run: () => {
      if (held && worktree?.isCurrent(held) && session.pendingRow.value?.mergeId === mergeId) void worktree.reconstruct()
    },
  })
}

const files = computed(() => session.state.conflict?.files ?? null)
// the conflicts answer of this row's merge says it is a Graph card result's merge.
const graphMerge = computed(() => {
  const conflict = session.state.conflict
  return !!conflict?.graphMerge && conflict.mergeId === session.pendingRow.value?.mergeId
})
/** Opens the card whose result this merge carries (the Designer finds it by the merge session id). */
function openCard(): void {
  const flowId = session.state.flow?.groupId
  const mergeId = session.state.conflict?.mergeId
  if (!flowId || typeof mergeId !== 'number') return
  window.dispatchEvent(new CustomEvent('fg:open_card_merge', { detail: { flowId, mergeId } }))
}
// Open files first, so the ones left are the ones shown. "Open" = the server has no resolution recorded for it.
const preview = computed(() => [...(files.value ?? [])].sort((a, b) => Number(!b.resolved) - Number(!a.resolved)).slice(0, FILE_PREVIEW))
const openCount = computed(() => (files.value ?? []).filter((f) => !f.resolved).length)
const companions = computed(() => session.state.conflict?.companionFiles ?? [])
const abortFailure = computed(() => session.state.conflict?.abortFailure ?? null)
const isAdmin = computed(() => ctx.isAdmin?.() === true)
const abortNotice = computed(() => session.state.notices.conflict?.code === 'abort_failed')
// Abort, force clean-up, rebuild and re-approval are PC-screen actions; their notes are not shown where the buttons are not.
const failureShown = computed(() => isDesktop.value && !!abortFailure.value?.reason && !abortNotice.value)
const canForce = computed(() => isDesktop.value && isAdmin.value && (!!abortFailure.value || abortNotice.value))
const target = computed(() => {
  const conflict = session.state.conflict
  return conflict?.targetBranch ?? conflict?.baseBranch ?? session.state.status?.baseBranch ?? t('gui.git.header.base_unset')
})
// No action before the conflicts answer says this is an ordinary merge, not a TR conflict;
// readOnly / 403 / busy turn all three off, `Resolve manually` included.
const actionable = computed(() => session.canMerge.value && session.conflictActionable.value && !worktree?.state.busy)
// Conflict handling is under project.git.merge: the server's sentence when it sent one, else the generic wording.
const mergeBlockedText = computed(() => session.state.mergeReason ?? t(session.state.readOnly ? 'gui.git.conflict.blocked.read_only' : 'gui.git.conflict.blocked.merge_read_only'))
const blockedText = computed(() => {
  if (actionable.value) return null
  if (session.state.mergeReadOnly) return mergeBlockedText.value
  if (session.state.forbidden) return t('gui.git.conflict.blocked.forbidden')
  if (session.state.busy) return t('gui.git.conflict.blocked.busy')
  if (session.pendingRow.value?.mergeId == null) return t('gui.git.conflict.blocked.missing_merge')
  if (session.state.conflictLoad === 'loading') return t('gui.git.conflict.loading')
  if (session.state.conflictLoad === 'error') return t('gui.git.conflict.blocked.load_failed')
  return t('gui.git.conflict.blocked.unavailable')
})

// A source that only sends ids still offers them (the id is the name then).
const providers = computed(() => {
  const list = session.state.providers
  if (!list) return []
  return list.providers?.length ? list.providers : list.providerIds.map((id) => ({ id, name: id }))
})
const providerName = (id: string | null) => (id ? providers.value.find((p) => p.id === id)?.name ?? id : t('gui.git.conflict.ai_server_default'))
const outcome = computed(() => session.state.aiOutcome)
const outcomeText = computed(() => {
  const value = outcome.value
  if (!value) return ''
  return t('gui.git.conflict.ai_ended', { status: value.status ?? '—', name: providerName(value.providerId), n: value.remaining })
})

// The failed attempt the server recorded for THIS session; not while a resolver is working again.
const failedAttempt = computed(() => {
  const conflict = session.state.conflict
  const attempt = conflict?.resolverAttempt
  if (!attempt || attempt.state !== 'failed' || conflict?.mergeId !== session.pendingRow.value?.mergeId) return null
  return attempt
})
// A cancelled run leaves the regular [AI 해결] action available.
const aiStopped = computed(() => failedAttempt.value?.code === 'cancelled')
const failedWhy = computed(() => {
  const attempt = failedAttempt.value
  if (!attempt) return ''
  if (attempt.code === 'conflict_supersede_invalid' && attempt.lineCount) return t('gui.git.conflict.ai_why.lines', { n: attempt.lineCount })
  if (attempt.code === 'conflict_side_dropped' || attempt.code === 'conflict_supersede_invalid') return t('gui.git.conflict.ai_why.dropped')
  if (attempt.code === 'conflict_markers_remain') return t('gui.git.conflict.ai_why.markers')
  if (attempt.code === 'cancelled') return t('gui.git.conflict.ai_why.cancelled')
  return t('gui.git.conflict.ai_why.ended')
})

const noticeText = computed(() => {
  const notice = session.state.notices.conflict
  return notice ? t(`gui.git.notice.${notice.code}`, { ...(notice.params ?? {}) }) : null
})

const execution = computed(() => worktree?.state.execution ?? null)
const aiFailed = computed(() => !!failedAttempt.value || execution.value?.conflictAi?.state === 'failed')
const autoPickKey = computed(() => {
  const run = execution.value
  if (!run || run.status !== 'running' || run.mergeId == null || run.conflictAi?.state === 'running' || isResolving(session.state.ai)) return null
  if (!aiFailed.value && run.steps[run.cursor] !== 'update') return null
  const attemptRun = failedAttempt.value?.runId ?? (run.conflictAi?.state === 'failed' ? run.conflictAi.runId : null)
  return `${run.mergeId}:${attemptRun ?? (aiFailed.value ? 'failed' : '')}`
})
const failedProviderId = computed(() => {
  if (!aiFailed.value) return null
  const named = failedAttempt.value?.provider ?? execution.value?.conflictAi?.provider ?? null
  const hit = named ? providers.value.find((p) => p.id === named || p.name === named)?.id : null
  return hit ?? session.state.aiProviderId ?? lastProvider(session.state.projectId)
})
const initialPick = computed(() => {
  const preferred = session.preferredProviderId.value
  const failed = failedProviderId.value
  if (!failed || preferred !== failed) return preferred
  // The failed AI was just saved as the last choice; the one that was in force right before this merge's latest run comes back first.
  const prior = priorProvider(session.state.projectId, session.pendingRow.value?.mergeId ?? null)
  if (prior && prior !== failed && providers.value.some((p) => p.id === prior)) return prior
  const fallback = session.defaultProviderId.value
  return (fallback && fallback !== failed ? fallback : providers.value.find((p) => p.id !== failed)?.id) ?? preferred
})
const providerSearch = ref('')
const filteredProviders = computed(() => [...providers.value]
  .sort((a, b) => Number(b.id === initialPick.value) - Number(a.id === initialPick.value))
  .filter(p => p.name.toLowerCase().includes(providerSearch.value.toLowerCase())))
const pickerOpen = ref(false)
// Pulled left (arrow kept on the button) only when the panel edge would cut the popover.
const pickerShift = ref<Record<string, string>>({})
function fitPicker(): void {
  const node = picker.value
  if (!node) return
  const box = node.getBoundingClientRect()
  const edge = (node.closest('.designer-right-pane') ?? document.documentElement).getBoundingClientRect().right - 8
  // measured in viewport px; the popover's own px are the Git panel's, which the Designer font size zooms.
  const shift = Math.max(0, Math.round((box.right - edge) / zoomOf(node)))
  pickerShift.value = shift ? { transform: `translateX(-${shift}px)`, '--gx-arrow-x': `${16 + shift}px` } : {}
}
const picked = ref<string | null>(null)
const picker = ref<HTMLElement | null>(null)
const pickButton = ref<HTMLElement | null>(null)

function openPicker(): void {
  session.ensureProviders()
  picked.value = initialPick.value
  pickerOpen.value = true
}
function closePicker(): void {
  if (!pickerOpen.value) return
  pickerOpen.value = false
  if (autoPickKey.value) dismissedPickers.add(autoPickKey.value)
}
function togglePicker(): void {
  if (pickerOpen.value) closePicker()
  else openPicker()
}

watch(
  () => initialPick.value,
  (id) => {
    if (pickerOpen.value && !picked.value) picked.value = id
  },
)
watch(
  [autoPickKey, actionable],
  ([key, ok], [prevKey]) => {
    if (!key || !ok || dismissedPickers.has(key)) return
    if (!pickerOpen.value) openPicker()
    else if (key !== prevKey) picked.value = initialPick.value
  },
  { immediate: true },
)

function start(): void {
  const providerId = providers.value.length ? picked.value : null
  closePicker()
  void session.startAi('conflict', providerId)
}

// Outside click / Escape close the popover; it is anchored to its button, not a modal.
function onDocumentDown(event: MouseEvent): void {
  const node = event.target as Node | null
  if (designerHidden() || !node || picker.value?.contains(node) || pickButton.value?.contains(node)) return
  closePicker()
}
function onKey(event: KeyboardEvent): void {
  if (event.key === 'Escape' && !designerHidden()) closePicker()
}
watch(pickerOpen, (open) => {
  if (open) {
    pickerShift.value = {}
    void nextTick(() => {
      fitPicker()
      document.addEventListener('mousedown', onDocumentDown)
      document.addEventListener('keydown', onKey)
    })
  } else {
    document.removeEventListener('mousedown', onDocumentDown)
    document.removeEventListener('keydown', onKey)
  }
}, { immediate: true })
watch(actionable, (value) => {
  if (!value) pickerOpen.value = false
})
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocumentDown)
  document.removeEventListener('keydown', onKey)
})

function openResolver(path: string | null): void {
  const first = path ?? (files.value ?? []).find((f) => !f.resolved)?.path ?? files.value?.[0]?.path ?? null
  session.openConflictWindow(t('gui.git.window.conflict_title'), first)
}

// [병합 중단] closes the conflict review and cancels the approval parked on it; the confirm text says what stays (§3.2).
const { askAbort, askForceCleanup } = useAbortMergeConfirm()
</script>

<style scoped>
.gx-abort-failure { display: flex; flex-direction: column; gap: 3px; }
.gx-abort-failure code { display: block; overflow-wrap: anywhere; font-size: var(--fg2-theme-fs-sub, 11.5px); }
.gx-ai-failed { display: flex; flex-direction: column; gap: 3px; }
.gx-ai-failed code { display: block; overflow-wrap: anywhere; font-size: var(--fg2-theme-fs-sub, 11.5px); }
.gx-ai-stopped { display: flex; align-items: center; gap: 6px; }
.gx-ai-stopped::before { content: ''; flex: none; width: 7px; height: 7px; border-radius: 2px; background: currentColor; opacity: 0.7; }
.gx-companions { display: flex; flex-direction: column; gap: 2px; margin-top: 6px; }
/* a card result's conflict is a blue note with [→ Go to card], never a dead end. */
.gx-card-handled { display: flex; flex-direction: column; gap: 3px; margin-top: 6px; padding: 10px 12px; border: 1px solid var(--fg2-theme-info-line, rgba(75, 163, 255, 0.4)); border-radius: 8px; background: var(--fg2-theme-info-bg, rgba(75, 163, 255, 0.1)); }
.gx-card-handled b { color: var(--fg2-accent, #7cc0ff); font-size: var(--fg2-theme-fs-body, 12.5px); }
.gx-card-handled span { color: var(--fg2-theme-text-2, #c0d0e2); font-size: 12px; line-height: 1.5; }
.gx-card-handled-btns { display: flex; margin-top: 8px; }
.gx-card-handled-go { display: inline-flex; align-items: center; gap: 6px; height: 24px; padding: 0 8px; border: 1px solid var(--fg2-theme-line-strong, #2b4566); border-radius: var(--fg2-theme-r, 7px); background: var(--fg2-btn, #13263d); color: var(--fg2-theme-text, #dbe8f6); font: inherit; font-size: var(--fg2-theme-fs-sub, 11.5px); font-weight: 700; cursor: pointer; }
.gx-card-handled-go svg { width: 15px; height: 15px; }
.gx-card-handled-go:hover { filter: brightness(1.15); }
</style>
