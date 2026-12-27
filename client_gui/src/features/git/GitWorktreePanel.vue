<template>
  <section v-if="wt.gateOpen.value" class="gw-panel" data-test="git-worktree" :data-state="areaState">
    <p v-if="areaState === 'loading'" class="gw-summary is-muted" data-test="git-worktree-loading">{{ t('gui.git.worktree.loading') }}</p>
    <p v-else-if="areaState === 'failed'" class="gw-line is-error" data-test="git-worktree-error">
      <span>{{ t(`gui.git.worktree.read_${wt.state.statusError ?? 'failed'}`) }}</span>
      <button type="button" class="gw-link" data-test="git-worktree-retry" @click="wt.refresh()">{{ t('gui.git.worktree.retry') }}</button>
    </p>
    <template v-else>
      <p v-if="wt.state.statusError === 'network'" class="gw-line is-error" data-test="git-worktree-stale">
        {{ t('gui.git.worktree.read_network') }}
      </p>
      <p v-else-if="wt.state.statusError === 'forbidden'" class="gw-line is-error" data-test="git-worktree-forbidden">
        {{ t('gui.git.worktree.read_forbidden') }}
      </p>
      <p v-if="areaState === 'unavailable'" class="gw-summary is-muted" data-test="git-worktree-unavailable">{{ t('gui.git.worktree.unavailable') }}</p>
      <GitQuickActions v-if="areaState === 'ready'" @details="openWindow" @settings="emit('settings')" @station="emit('station')">
        <template #footer="{ open, label, toggle }">
          <nav class="gq-footer is-row">
            <button type="button" class="gq-each" data-test="git-individual" :aria-expanded="open" :title="label" :aria-label="label" @click="toggle"><GitIcon name="down" /></button>
            <button type="button" data-test="git-open-station" :title="t('gui.git.header.station')" :aria-label="t('gui.git.header.station')" @click="emit('station')"><GitIcon name="git" /></button>
            <button type="button" data-test="git-worktree-entry" data-tab="diff" :title="t('gui.git.worktree.nav.diff')" :aria-label="t('gui.git.worktree.nav.diff')" @click="openWindow('diff')"><GitIcon name="diff" /></button>
          </nav>
        </template>
      </GitQuickActions>
      <nav v-else class="gq-footer">
        <button type="button" data-test="git-worktree-entry" data-tab="merge" :title="t('gui.git.worktree.nav.merge')" :aria-label="t('gui.git.worktree.nav.merge')" @click="openWindow('merge')"><GitIcon name="merge" /></button>
        <button type="button" data-test="git-open-station" :title="t('gui.git.header.station')" :aria-label="t('gui.git.header.station')" @click="emit('station')"><GitIcon name="git" /></button>
        <button type="button" data-test="git-worktree-entry" data-tab="diff" :title="t('gui.git.worktree.nav.diff')" :aria-label="t('gui.git.worktree.nav.diff')" @click="openWindow('diff')"><GitIcon name="diff" /></button>
      </nav>
    </template>
    <GitWorktreeWindow
      v-if="wt.gateOpen.value"
      ref="windowRef"
      v-model:tab="tab"
      v-model:minimized="windowMinimized"
      :open="windowOpen"
      @close="closeWindow"
    />
  </section>
</template>

<script setup lang="ts">
// the worktree area of the Git tab. The work branch, Base and
// refresh stay the GitHeader's.
//
// the tab keeps only a summary and four entries (R, v27): the
// `Change / Stage / Unapplied` counts and `File management` / `Base Apply` / `Diff` / `Status`, four equal rows.
// The changed-files list, the commit line, the merge target and the panes moved into one Git
// modeless (GitWorktreeWindow) every entry opens on its own tab. Without a workspace (W2) the
// entries stay; the window shows what is left there (Fetch and the follow-up Push).
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import GitWorktreeWindow from './GitWorktreeWindow.vue'
import GitQuickActions from './GitQuickActions.vue'
import GitIcon from './GitIcon.vue'
import { useGitWorktree } from './gitWorktreeSession'
import type { GitWorktreeTab } from './types'

const { t } = useI18n()
const { worktree: wt } = useGitWorktree()
// A stopped run's fix may open the Git settings or the Git station, which the Git tab owns.
const emit = defineEmits<{ settings: []; station: [] }>()

const status = computed(() => wt.state.status)

// W1 reading / a read failure with nothing to show / W2 no workspace / the area itself.
const areaState = computed(() => {
  const s = status.value
  if (!s) return wt.state.statusError ? 'failed' : 'loading'
  if (!s.worktreeAvailable) return 'unavailable'
  return 'ready'
})

// One window for the four entries: an entry opens it on its tab, or brings it back there — restored
// and in front of the other modeless windows, which the entry (outside the window) does not do by
// itself.
const windowOpen = ref(false)
const windowMinimized = ref(false)
const tab = ref<GitWorktreeTab>('files')
const windowRef = ref<InstanceType<typeof GitWorktreeWindow> | null>(null)

function openWindow(next: GitWorktreeTab): void {
  if (!wt.gateOpen.value) return
  const wasOpen = windowOpen.value
  tab.value = next
  windowMinimized.value = false
  windowOpen.value = true
  if (wasOpen) windowRef.value?.bringToFront()
}

function closeWindow(): void {
  windowOpen.value = false
  windowMinimized.value = false
  tab.value = 'files'
}

// Another project / Flow is another worktree: the window closes, as its dialogs do (§3-2-2 ①).
const context = computed(() => {
  const ticket = wt.ticket()
  return ticket ? `${ticket.projectId}\n${ticket.groupId}` : null
})
// Reset synchronously even when a gate closes and reopens within one Vue render batch.
watch(context, (next, previous) => {
  if (next !== previous) closeWindow()
}, { flush: 'sync' })
</script>

<style scoped>
/* v16 mockup footer: a rule, then the Git station and Diff icon buttons (status stays a tab of the Git window). */
.gq-footer { display:flex; justify-content:flex-end; gap:6px; border-top:1px solid var(--fg2-theme-line, #1b2b42); padding-top:8px; margin-top:10px }
.gq-footer button { display:inline-grid; place-items:center; width:28px; height:28px; padding:0; border:1px solid var(--fg2-theme-line-strong, #2a3a52); border-radius:var(--fg2-theme-r, 6px); background:transparent; color:var(--fg2-theme-text-2, #d6e3f2); cursor:pointer }
.gq-footer button:hover { border-color:var(--fg2-accent, #4ba3ff) }
/* Under the run box: no rule, the individual actions' toggle at the left end and their list right below. */
.gq-footer.is-row { margin-top:0; padding-top:0; border-top:0 }
.gq-footer .gq-each { margin-right:auto }
.gq-footer .gq-each[aria-expanded='true'] { background:var(--fg2-selected, #1d3a63); border-color:var(--fg2-accent, #4ba3ff); color:var(--fg2-theme-text, #fff) }
/* 32px buttons 12px apart, each with a centred 44px touch area; the right padding keeps the last area inside. */
html[data-device]:not([data-device='desktop']) .gq-footer { gap:12px; padding-right:6px }
html[data-device]:not([data-device='desktop']) .gq-footer.is-row { padding-left:6px }
html[data-device]:not([data-device='desktop']) .gq-footer button { position:relative; width:32px; height:32px }
html[data-device]:not([data-device='desktop']) .gq-footer button::after { content:''; position:absolute; top:50%; left:50%; width:44px; height:44px; transform:translate(-50%, -50%) }
</style>

