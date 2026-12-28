<template>
  <!-- the Commit reflection window of one card (modeless, view only; Mockup v2 ②): the title says "View only" and holds [Download all (zip)];
       its commits newest first, each with a kind badge, its short id, subject, time and file count, and its files with a
       coloured M / A / D badge and "View ›"; a file opens the Compare files window. A commit whose reflection could not be
       made says so ("기록 안 됨") and lists no files. A merge lists only the files it changed beyond the work commit
       (the same ones are counted in its line, not listed again). A commit a rewind took out of the source stays in the
       list and says when, whether or not the rewind left a commit of its own. Nothing here changes a reflection. -->
  <ModelessShell
    ref="shell"
    kind-color="#8b9bb2"
    :open="true"
    :initial-x="win.x"
    :initial-y="win.y"
    :initial-width="560"
    :initial-height="520"
    :min-width="340"
    :min-height="240"
    :minimized="win.minimized"
    @update:minimized="(value: boolean) => setReflectionResultMinimized(win.key, value)"
    @close="closeReflectionResultWindow(win.key)"
  >
    <template #header>
      <span class="reflection-heading" data-test="reflection-heading">
        <span class="reflection-heading-kind">{{ t(k('title')) }}</span>
        <span class="reflection-heading-card" :title="heading">{{ heading }}</span>
        <span class="reflection-readonly" data-test="reflection-readonly">{{ t(k('view_only')) }}</span>
      </span>
    </template>
    <template #actions>
      <span class="reflection-bar-actions" @mousedown.stop>
        <Button size="sm" variant="primary" :disabled="!list || list.summary.commitCount === 0" :loading="zipBusy" data-test="reflection-zip" @click="downloadZip">⇩ {{ t(k('zip')) }}</Button>
      </span>
    </template>

    <div class="reflection-window" data-test="reflection-window" :data-state="state" :data-node="win.card.nodeKey">
      <div class="reflection-bar">
        <span class="reflection-summary" :title="summaryText" data-test="reflection-summary">
          <template v-if="list">{{ reflectionSummaryWords(list.summary, t) }}<ReflectionChangeBadge v-for="kind in kinds" :key="kind.type" class="reflection-summary-kind" :type="kind.type" :count="kind.n" /></template>
        </span>
        <span class="reflection-bar-actions" @mousedown.stop>
          <IconButton :label="t(k('reload'))" :title="t(k('reload'))" variant="secondary" size="sm" :disabled="state === 'loading'" data-test="reflection-reload" @click="load">↻</IconButton>
        </span>
      </div>

      <div v-if="actionError" class="reflection-note reflection-note--danger" role="alert" data-test="reflection-action-error">{{ t(k(`error.${actionError}`)) }}</div>
      <div v-if="list && !list.summary.storeAvailable" class="reflection-note reflection-note--warning" data-test="reflection-store-unavailable">{{ t(k('store_unavailable')) }}</div>

      <div v-if="state === 'loading' && !list" class="reflection-note" data-test="reflection-loading">{{ t(k('loading')) }}</div>
      <div v-else-if="state === 'error' && !list" class="reflection-note reflection-note--danger" data-test="reflection-error">{{ t(k(`error.${errorKey}`)) }}</div>
      <div v-else-if="list && !list.commits.length" class="reflection-note" data-test="reflection-empty">{{ t(k('empty')) }}</div>

      <ul v-else-if="list" class="reflection-commits" data-test="reflection-commits">
        <li v-for="commit in list.commits" :key="commit.key" class="reflection-commit" data-test="reflection-commit" :data-kind="commit.kind" :data-recorded="commit.recorded ? 'true' : 'false'" :data-rewound="commit.rewoundAt ? 'true' : 'false'">
          <div class="reflection-commit-head">
            <span class="reflection-badge reflection-badge--kind" data-test="reflection-kind" :data-kind="commit.kind">{{ kindLabel(commit.kind) }}</span>
            <code class="reflection-sha" :title="commit.sha">{{ commit.short }}</code>
            <span v-if="commitLabel(commit)" class="reflection-subject" :title="commit.subject ?? undefined" data-test="reflection-subject">{{ commitLabel(commit) }}</span>
            <span v-if="!commit.recorded" class="reflection-badge reflection-badge--unrecorded" :title="commit.errorCode ?? undefined" data-test="reflection-unrecorded">{{ t(k('unrecorded')) }}</span>
            <span v-else class="reflection-count" data-test="reflection-commit-meta">{{ commitMeta(commit) }}</span>
          </div>
          <div v-if="commit.rewoundAt" class="reflection-rewound" data-test="reflection-rewound">{{ [t(k('rewound')), reflectionTimeText(commit.rewoundAt)].filter(Boolean).join(' · ') }}</div>
          <ul v-if="commit.recorded && commit.files.length" class="reflection-files">
            <li v-for="file in commit.files" :key="file.fileId">
              <button type="button" class="reflection-file" :title="fileTitle(file)" data-test="reflection-file" :data-change="file.changeType" @click="openFile(commit, file)">
                <ReflectionChangeBadge :type="file.changeType" data-test="reflection-change" />
                <span class="reflection-path">{{ file.path }}</span>
                <span class="reflection-file-view" data-test="reflection-file-view">{{ t(k('view')) }} ›</span>
              </button>
            </li>
          </ul>
        </li>
      </ul>
    </div>
  </ModelessShell>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import IconButton from '@/components/ui/IconButton.vue'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { reflectionListRead, reflectionZipDownload, type ReflectionCommit, type ReflectionFile, type ReflectionList } from './reflectionApi'
import ReflectionChangeBadge from './ReflectionChangeBadge.vue'
import { reflectionKindCounts, reflectionKindKnown, reflectionSummaryText, reflectionSummaryWords, reflectionTimeText, type ReflectionErrorKey } from './reflectionModel'
import {
  closeReflectionResultWindow, openReflectionDiffWindow, reflectionErrorOf, setReflectionResultMinimized, type ReflectionCardName, type ReflectionResultWin,
} from './reflectionWindows'

const props = defineProps<{ win: ReflectionResultWin }>()

const { t } = useI18n()
const k = (key: string) => `gui.reflection_window.${key}`

const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const list = ref<ReflectionList | null>(null)
const state = ref<'loading' | 'ready' | 'error'>('loading')
const errorKey = ref<ReflectionErrorKey>('failed')
const actionError = ref<ReflectionErrorKey | null>(null)
const zipBusy = ref(false)
let generation = 0

function load(): void {
  const mine = ++generation
  state.value = 'loading'
  reflectionListRead(props.win.card.flowId, props.win.card.nodeKey).then(
    (value) => {
      if (mine !== generation) return
      list.value = value
      state.value = 'ready'
    },
    (failure) => {
      if (mine !== generation) return
      errorKey.value = reflectionErrorOf(failure)
      state.value = 'error'
    },
  )
}

onMounted(load)
watch(() => props.win.raise, () => shell.value?.bringToFront())

const nameOf = (name: ReflectionCardName) => `${t(name.labelKey)} ${name.local}`
const heading = computed(() => (props.win.card.heading ? nameOf(props.win.card.heading) : props.win.card.title))

const summaryText = computed(() => (list.value ? reflectionSummaryText(list.value.summary, t) : ''))

/** The M / A / D numbers of the summary, for the coloured badges. */
const kinds = computed(() => (list.value ? reflectionKindCounts(list.value.summary) : []))

/** "11-26 20:58 · 4Files": the commit's time and its listed files; a merge adds the files its work commit already lists
 *  ("Same as work commit 5Files"), which are not listed again (a merge that changed nothing else is one line). */
function commitMeta(commit: ReflectionCommit): string {
  const listed = commit.files.length || !commit.repeatedFileCount ? t(k('files_count'), { n: commit.files.length }) : null
  const same = commit.repeatedFileCount ? t(k('files_same_as_work'), { n: commit.repeatedFileCount }) : null
  return [reflectionTimeText(commit.createdAt), listed, same].filter(Boolean).join(' · ')
}

const kindLabel = (kind: string) => (reflectionKindKnown(kind) ? t(k(`kind.${kind}`)) : kind)

/** The line a join's merge brought in and the last card of that line ("Line 2 · Work #3"); any other commit its subject. */
function commitLabel(commit: ReflectionCommit): string | null {
  if (commit.lineNo === null) return commit.subject
  const line = t(k('line_no'), { line: commit.lineNo })
  const source = commit.sourceNodeKey ? props.win.card.sources?.[commit.sourceNodeKey] : undefined
  return source ? `${line} · ${nameOf(source)}` : line
}

function fileTitle(file: ReflectionFile): string {
  return file.pathUtf8 ? file.path : `${file.path} (${t(k('path_not_utf8'))})`
}

function openFile(commit: ReflectionCommit, file: ReflectionFile): void {
  openReflectionDiffWindow(props.win.card, { fileId: file.fileId, path: file.path, changeType: file.changeType, commitShort: commit.short })
}

async function downloadZip(): Promise<void> {
  if (zipBusy.value) return
  zipBusy.value = true
  actionError.value = null
  try {
    await reflectionZipDownload(props.win.card.flowId, props.win.card.nodeKey)
  } catch (failure) {
    actionError.value = reflectionErrorOf(failure)
  } finally {
    zipBusy.value = false
  }
}
</script>

<style scoped>
.reflection-heading { display: inline-flex; align-items: center; gap: 8px; min-width: 0; max-width: 100%; }
.reflection-heading-kind { flex: 0 0 auto; font-weight: 700; }
.reflection-readonly { flex: 0 0 auto; padding: 0 8px; border: 1px solid var(--fg2-line-strong); border-radius: 999px; color: var(--fg2-muted); font-size: 11px; font-weight: 500; line-height: 18px; }
.reflection-heading-card { min-width: 0; overflow: hidden; color: var(--fg2-muted); font-size: 11.5px; font-weight: 500; text-overflow: ellipsis; white-space: nowrap; }
.reflection-window { display: flex; flex-direction: column; gap: 10px; min-width: 0; font-size: 12.5px; line-height: 1.55; }
.reflection-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.reflection-summary { color: var(--fg2-muted); font-variant-numeric: tabular-nums; }
.reflection-summary-kind { margin-left: 4px; }
.reflection-bar-actions { display: inline-flex; align-items: center; gap: 6px; }
.reflection-note { padding: 12px 4px; color: var(--fg2-muted); }
.reflection-note--danger { color: var(--fg2-status-danger-fg); }
.reflection-note--warning { color: var(--fg2-status-warning-fg, var(--fg2-muted)); padding: 4px; }
.reflection-commits, .reflection-files { display: flex; flex-direction: column; margin: 0; padding: 0; list-style: none; }
.reflection-commits { gap: 8px; }
.reflection-commit { padding: 8px 10px; border: 1px solid var(--fg2-line); border-radius: var(--fg2-control-radius); }
.reflection-commit[data-recorded='false'] { border-color: var(--fg2-status-danger-border, var(--fg2-line-strong)); }
.reflection-commit-head { display: flex; align-items: center; gap: 8px; min-width: 0; }
.reflection-sha { flex: 0 0 auto; color: var(--fg2-muted); font-size: 11.5px; }
.reflection-subject { min-width: 0; flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.reflection-count { flex: 0 0 auto; margin-left: auto; color: var(--fg2-muted); font-size: 11.5px; }
.reflection-commit[data-rewound='true'] .reflection-subject { color: var(--fg2-muted); }
.reflection-rewound { margin-top: 2px; font-size: 11.5px; font-weight: 700; font-variant-numeric: tabular-nums; }
.reflection-files { gap: 2px; margin-top: 6px; }
.reflection-file { display: flex; align-items: center; gap: 8px; width: 100%; padding: 2px 4px; border: 0; border-radius: 4px; background: transparent; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.reflection-file:hover { background: var(--fg2-line); }
.reflection-file-view { flex: 0 0 auto; margin-left: auto; color: var(--fg2-muted); font-size: 11.5px; }
.reflection-path { flex: 0 1 auto; min-width: 0; overflow: hidden; font-family: ui-monospace, monospace; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.reflection-badge { flex: 0 0 auto; padding: 0 6px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-pill, 999px); font-size: 11px; font-weight: 700; line-height: 18px; text-align: center; }
/* the kind of a commit (Mockup v2 ②): work blue, merge violet, conflict resolution orange, revert teal */
.reflection-badge--kind { border-radius: 4px; }
.reflection-badge--kind[data-kind='work'] { border-color: #4c6fae; color: #9ec1ff; }
.reflection-badge--kind[data-kind='merge'] { border-color: #7a5bb5; color: #c5a3ff; }
.reflection-badge--kind[data-kind='conflict_resolution'] { border-color: #b5703f; color: #ffb38a; }
.reflection-badge--kind[data-kind='revert'] { border-color: #3f8f84; color: #8fd6c9; }
.reflection-badge--unrecorded { margin-left: auto; border-color: var(--fg2-status-danger-border, var(--fg2-line-strong)); color: var(--fg2-status-danger-fg, inherit); }
</style>

