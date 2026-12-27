<template>
  <ModelessShell
    ref="shell"
    :open="true"
    :title="name"
    kind="document"
    kind-color="var(--fg2-blue)"
    font-area="code"
    :initial-x="initial.x"
    :initial-y="initial.y"
    :initial-width="initial.width"
    :initial-height="initial.height"
    :min-width="Math.min(MIN_WIDTH, initial.width)"
    :min-height="Math.min(MIN_HEIGHT, initial.height)"
    v-model:minimized="minimized"
    @close="emit('close')"
  >
    <section class="fv fv-win" data-test="file-viewer" :data-file-path="path" :aria-label="path">
      <div class="fv-path" :title="path" data-test="file-viewer-path">
        <StatusBadge v-if="change" :status="change.status" class="fv-status" />{{ path }}
      </div>
      <div v-if="change && state !== 'loading' && state !== 'error'" class="fv-sides" data-test="file-change-sides">
        <span class="fv-side-old" :title="oldName">{{ oldName }}</span><span class="fv-side-new" :title="flowName">{{ flowName }}</span>
      </div>
      <LoadingState v-if="state === 'loading'" size="sm" :label="t('gui.designer.file_explorer.viewer_loading')" />
      <ErrorState v-else-if="state === 'error'" compact :title="t('gui.designer.file_explorer.viewer_failed')" data-test="file-viewer-error">
        <template #action>
          <Button variant="secondary" size="sm" class="fv-retry" data-test="file-viewer-retry" @click="load">{{ t('gui.common.retry') }}</Button>
        </template>
      </ErrorState>
      <EmptyState v-else-if="state !== 'ready'" compact :title="notice" data-test="file-viewer-notice" />
      <div v-else-if="change" class="fv-code" tabindex="0" data-test="file-change-lines">
        <div class="fv-lines">
          <template v-for="(row, i) in shownRows" :key="i">
            <div v-if="row.type === 'gap'" class="fv-gap" data-test="file-change-gap">{{ t('gui.conversation.diff.omitted_lines', { n: row.count }) }}</div>
            <div v-else-if="row.type === 'unaligned'" class="fv-unaligned" data-test="file-change-unaligned">{{ tm('unaligned', { del: row.del, add: row.add }) }}</div>
            <div v-else class="fv-dl" :class="[`fv-dl--${row.line.kind}`, { 'fv-dl--unaligned': row.unaligned }]">
              <span class="fv-dn">{{ row.line.oldNo ?? '' }}</span><span class="fv-dn">{{ row.line.newNo ?? '' }}</span><span class="fv-ds">{{ SIGNS[row.line.kind] }}</span><span class="fv-dt">{{ row.line.text }}</span>
            </div>
          </template>
          <div v-if="hiddenLines > 0" class="fv-more" data-test="file-change-more">
            <span>{{ hiddenChanges > 0 ? t('gui.conversation.diff.remaining_changes', { n: hiddenChanges }) : t('gui.conversation.diff.more_lines', { n: hiddenLines }) }}</span>
            <button type="button" class="fv-more-btn" data-test="file-change-show-more" @click="rowLimit += MAX_DIFF_LINES">{{ t('gui.conversation.diff.show_more') }}</button>
          </div>
        </div>
      </div>
      <div v-else class="fv-code" tabindex="0" data-test="file-viewer-text">
        <pre class="fv-gutter" aria-hidden="true">{{ gutter }}</pre>
        <pre class="fv-text">{{ text }}</pre>
      </div>
    </section>
  </ModelessShell>
</template>

<script setup lang="ts">
// Read-only viewer of one Flow worktree file (files/src-content). `version` grows each time the file is opened again:
// the window comes to the front and reads the file anew.
//
// The window opens inside the viewport and stays there: on a narrow (touch) screen it is made narrower and moved in, so
// its title bar with − / × is always reachable, and a resize or a taskbar change fits it again. Its accent is the theme's
// --fg2-blue (title bar stripe and taskbar item). The file's size is asked first (HEAD, Content-Length) and a file above
// MAX_BYTES shows its notice without its body ever being requested.
//
// With `change` it shows the file's lines against the Flow's parent branch instead (outside the Designer, which has its own
// Modify Confirm): the same window, the diff read on the change list's comparison and kept only if the answer names the same.
// Its lines are the changed ones with a few lines around them (fileChangeRows): the page limit counts those rows and
// "더 보기" shows the next page, so a change far down a long file is never left out. A comparison without an added or
// removed line says what really differs (an empty file added / deleted, only a newline or line endings) instead of
// "차이 없음". A middle part the comparison could not align (too many lines) is marked and not counted as changes.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useMobileMessages } from '@/app/mobile/mobileMessages'
import { diffLines } from '@/features/conversation'
import { useProjectStore } from '@/features/project'
import Button from '../../components/ui/Button.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import ErrorState from '../../components/ui/ErrorState.vue'
import LoadingState from '../../components/ui/LoadingState.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import { modelessTaskbarHeight } from '../../core/overlay/modelessRegistry'
import {
  CHANGE_ALIGN_CELLS,
  classifyChange,
  isCountedChange,
  projectChangeRows,
  type ChangeOutcome,
  type ChangeRow,
} from './fileChangeRows'
import type { ChangeBasis, ChangeStatus } from './fileExplorerModel'
import StatusBadge from './StatusBadge.vue'

const props = withDefaults(defineProps<{
  projectId: string
  groupId: string
  path: string
  version?: number
  index?: number
  change?: (ChangeBasis & { status: ChangeStatus }) | null
  /** The Flow's side of a change. */
  flowName?: string
}>(), { version: 0, index: 0, change: null, flowName: '' })
const emit = defineEmits<{ close: [] }>()

// A larger file is not read at all (checked by size before the body); MAX_CHARS still guards a file that grew in between.
const MAX_BYTES = 2_000_000
const MAX_CHARS = 2_000_000
const MAX_DIFF_LINES = 2000
const SIGNS = { context: ' ', add: '+', del: '-' } as const
const WIDTH = 720
const HEIGHT = 520
const MIN_WIDTH = 320
const MIN_HEIGHT = 200
// Space kept between the window and the viewport edges.
const EDGE = 8

interface Geometry { x: number; y: number; width: number; height: number }

function within(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(value, max))
}

function viewport(): { width: number; height: number } {
  return { width: window.innerWidth, height: Math.max(0, window.innerHeight - modelessTaskbarHeight.value) }
}

// Each further viewer opens a step lower and to the right, as far as the viewport allows.
function initialGeometry(): Geometry {
  const offset = 80 + (props.index % 8) * 24
  if (typeof window === 'undefined') return { x: offset, y: offset, width: WIDTH, height: HEIGHT }
  return fitted({ x: offset, y: offset, width: WIDTH, height: HEIGHT })
}

// The same place and size, made smaller and moved only as far as the viewport needs.
function fitted(g: Geometry): Geometry {
  const view = viewport()
  const width = Math.min(g.width, Math.max(0, view.width - 2 * EDGE))
  const height = Math.min(g.height, Math.max(0, view.height - 2 * EDGE))
  return {
    x: within(g.x, EDGE, view.width - width - EDGE),
    y: within(g.y, EDGE, view.height - height - EDGE),
    width,
    height,
  }
}

const initial = initialGeometry()

const { t } = useI18n()
const projectStore = useProjectStore()
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const minimized = ref(false)
// `ChangeOutcome`s other than 'lines' end in a one-line notice instead of the line view.
const state = ref<'loading' | 'ready' | 'error' | 'empty' | 'binary' | 'too_large' | Exclude<ChangeOutcome, 'lines'>>('loading')
const text = ref('')
const rows = ref<ChangeRow[]>([])
const rowLimit = ref(MAX_DIFF_LINES)
const shownRows = computed(() => rows.value.slice(0, rowLimit.value))
const hiddenRows = computed(() => rows.value.slice(rowLimit.value))
const hiddenLines = computed(() => hiddenRows.value.filter((row) => row.type === 'line').length)
// Only real changes count; lines of a part the comparison could not align are not changes (see fileChangeRows).
const hiddenChanges = computed(() => hiddenRows.value.filter(isCountedChange).length)
let seq = 0

const name = computed(() => props.path.split('/').pop() || props.path)
const oldName = computed(() => {
  if (!props.change) return ''
  const { base, merged } = props.change
  return merged ? t('gui.designer.file_explorer.before_merge', { branch: base }) : base
})
const gutter = computed(() => {
  const count = text.value.split('\n').length - (text.value.endsWith('\n') ? 1 : 0)
  return Array.from({ length: Math.max(count, 1) }, (_, i) => i + 1).join('\n')
})

// What a change view says besides added / removed lines (the other notices reuse the explorer's own messages).
// Registered per part under gui.mobile.fileViewer, like the other mobile parts (app/mobile/mobileMessages).
const tm = useMobileMessages('fileViewer', {
  ko: {
    added_empty: '빈 파일이 추가되었습니다.',
    deleted_empty: '빈 파일이 삭제되었습니다.',
    eol_end: '파일 끝의 줄바꿈만 달라졌습니다.',
    eol_style: '줄바꿈 방식(CRLF/LF)만 달라졌습니다.',
    eol_both: '줄바꿈 방식(CRLF/LF)과 파일 끝의 줄바꿈이 함께 달라졌습니다.',
    unaligned: '정확히 정렬하지 못한 구간입니다(삭제 {del}줄 · 추가 {add}줄). 같은 줄도 바뀐 것으로 표시되며 변경 줄 수에 넣지 않았습니다.',
  },
  en: {
    added_empty: 'An empty file was added.',
    deleted_empty: 'An empty file was deleted.',
    eol_end: 'Only the newline at the end of the file changed.',
    eol_style: 'Only the line endings (CRLF / LF) changed.',
    eol_both: 'Both the line endings (CRLF / LF) and the newline at the end of the file changed.',
    unaligned: 'This part could not be aligned exactly ({del} lines removed · {add} added). Identical lines are shown as changed here and are not counted as changes.',
  },
  ja: {
    added_empty: '空のファイルが追加されました。',
    deleted_empty: '空のファイルが削除されました。',
    eol_end: 'ファイル末尾の改行だけが変わりました。',
    eol_style: '改行コード(CRLF/LF)だけが変わりました。',
    eol_both: '改行コード(CRLF/LF)とファイル末尾の改行の両方が変わりました。',
    unaligned: 'この部分は正確に対応付けできませんでした(削除 {del} 行 · 追加 {add} 行)。同じ行も変更として表示され、変更行数には含めていません。',
  },
})

const notice = computed(() => {
  const s = state.value
  if (s === 'same') return t('gui.git.centerDiff.same')
  if (s === 'added_empty' || s === 'deleted_empty' || s === 'eol_end' || s === 'eol_style' || s === 'eol_both') return tm(s)
  return t(`gui.designer.file_explorer.viewer_${s}`)
})

async function loadChange(mine: number, change: ChangeBasis) {
  const diff = await projectStore.loadFlowFileDiff(props.projectId, props.groupId, props.path, { against: 'work_base', merged: change.merged })
  if (mine !== seq) return
  if (diff.baseBranch !== change.base || (diff.merged === true) !== change.merged) state.value = 'error'
  else if (diff.old.binary || diff.new.binary) state.value = 'binary'
  else if (diff.old.truncated || diff.new.truncated) state.value = 'too_large'
  else {
    const all = diffLines(diff.old.content, diff.new.content, CHANGE_ALIGN_CELLS)
    const outcome = classifyChange(diff.old, diff.new, all)
    rows.value = outcome === 'lines' ? projectChangeRows(all) : []
    state.value = outcome === 'lines' ? 'ready' : outcome
  }
}

async function load() {
  const mine = ++seq
  state.value = 'loading'
  text.value = ''
  rows.value = []
  rowLimit.value = MAX_DIFF_LINES
  try {
    if (props.change) {
      await loadChange(mine, props.change)
      return
    }
    const size = await projectStore.loadSourceFileSize(props.projectId, props.groupId, props.path)
    if (mine !== seq) return
    if (size === 0) {
      state.value = 'empty'
      return
    }
    if (size !== null && size > MAX_BYTES) {
      state.value = 'too_large'
      return
    }
    const content = await projectStore.loadSourceFileText(props.projectId, props.groupId, props.path)
    if (mine !== seq) return
    if (!content) state.value = 'empty'
    else if (content.includes('\u0000')) state.value = 'binary'
    else if (content.length > MAX_CHARS) state.value = 'too_large'
    else {
      text.value = content
      state.value = 'ready'
    }
  } catch {
    if (mine === seq) state.value = 'error'
  }
}

watch(() => [props.projectId, props.groupId, props.path, props.version, props.change?.base, props.change?.merged], async () => {
  minimized.value = false
  void load()
  await nextTick()
  shell.value?.bringToFront()
}, { immediate: true })

function fitViewport(): void {
  const panel = shell.value
  if (!panel) return
  const now = panel.geometry()
  const next = fitted(now)
  if (next.x !== now.x || next.y !== now.y || next.width !== now.width || next.height !== now.height) panel.setGeometry(next)
}

watch(modelessTaskbarHeight, () => { void nextTick(fitViewport) })
onMounted(() => window.addEventListener('resize', fitViewport))
onBeforeUnmount(() => window.removeEventListener('resize', fitViewport))
</script>

<style scoped>
.fv {
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 100%;
  min-height: 0;
  color: var(--fg2-text);
}

.fv-path {
  flex: none;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  color: var(--fg2-muted);
}

.fv-code {
  display: flex;
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-control-surface-flat);
}

.fv-code:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.fv-gutter,
.fv-text {
  margin: 0;
  padding: 8px 10px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.5;
}

.fv-gutter {
  position: sticky;
  left: 0;
  flex: none;
  text-align: right;
  color: var(--fg2-muted-2);
  background: var(--fg2-control-surface-flat);
  border-right: 1px solid var(--fg2-line);
  user-select: none;
}

.fv-text {
  flex: 1 0 auto;
  white-space: pre;
  user-select: text;
}

.fv-status {
  margin-right: 6px;
}

.fv-sides {
  display: grid;
  flex: none;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  font-size: 12px;
  font-weight: 600;
}

.fv-sides > span {
  overflow: hidden;
  padding: 5px 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fv-side-old {
  color: var(--fg2-blue);
}

.fv-side-new {
  border-left: 1px solid var(--fg2-line);
  color: var(--fg2-purple);
}

.fv-lines {
  flex: 1 0 auto;
  min-width: max-content;
  padding: 4px 0;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.5;
  user-select: text;
}

.fv-dl {
  display: flex;
  white-space: pre;
}

.fv-dl--add {
  background: var(--fg2-status-success-bg);
}

.fv-dl--del {
  background: var(--fg2-status-danger-bg);
}

.fv-dn {
  flex: none;
  min-width: 3.5ch;
  padding: 0 6px;
  text-align: right;
  color: var(--fg2-muted-2);
  user-select: none;
}

.fv-ds {
  flex: none;
  width: 2ch;
  color: var(--fg2-muted);
  user-select: none;
}

.fv-gap {
  padding: 0 10px;
  color: var(--fg2-muted);
  background: var(--fg2-control-surface-flat);
  user-select: none;
}

.fv-unaligned {
  padding: 4px 10px;
  color: var(--fg2-muted);
  background: var(--fg2-control-surface-flat);
  border-block: 1px var(--fg2-theme-solid, dashed) var(--fg2-line-strong);
  font-style: italic;
  user-select: none;
  /* The lines scroll sideways; the note stays where the viewer's own width is. */
  position: sticky;
  left: 0;
  width: max-content;
  max-width: 100%;
  white-space: normal;
}

.fv-dl--unaligned {
  opacity: 0.75;
}

.fv-more {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  color: var(--fg2-muted);
  /* The lines scroll sideways; the note and its button stay where the viewer's own width is. */
  position: sticky;
  left: 0;
  width: max-content;
  max-width: 100%;
}

.fv-more-btn {
  padding: 2px 10px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  cursor: pointer;
}

.fv-more-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}

@media (pointer: coarse) {
  .fv-gutter,
  .fv-text,
  .fv-lines {
    font-size: 13px;
  }
}

/* Phones and tablets: 32px viewer buttons with a 44px-high ::after touch area, like the explorer's. */
html[data-device]:not([data-device='desktop']) .fv-more-btn,
html[data-device]:not([data-device='desktop']) .fv-retry {
  position: relative;
  min-width: 44px;
  min-height: 32px;
  padding-inline: 14px;
}

html[data-device]:not([data-device='desktop']) .fv-more-btn::after,
html[data-device]:not([data-device='desktop']) .fv-retry::after {
  content: '';
  position: absolute;
  inset: -7px -1px; /* 1px border: 44px high */
}
</style>

<style>
/*
 * The window's −/□ and × come from ModelessShell (a small IconButton, 28px). The shell is outside this feature, and
 * its panel is teleported to <body>, so a scoped rule cannot reach it: this unscoped rule finds the panel that holds
 * a file viewer (:has) and gives its title-bar buttons the phone/tablet size (requirement 3.2-3). It also beats
 * the shell's taskbar-style sizes (22px / 26px). Desktop is not matched.
 * 32px buttons, 12px apart, in a title bar of at least 44px; a transparent ::after makes each touch area 44px.
 */
html[data-device]:not([data-device='desktop']) .ui-modeless-panel:has(.fv-win) .ui-modeless-titlebar {
  min-height: 44px;
}

html[data-device]:not([data-device='desktop']) .ui-modeless-panel:has(.fv-win) .ui-modeless-titlebar-actions {
  gap: 12px;
}

html[data-device]:not([data-device='desktop']) .ui-modeless-panel:has(.fv-win) .ui-modeless-titlebar-actions [data-modeless-action] {
  position: relative;
  width: 32px;
  min-width: 32px;
  height: 32px;
  min-height: 32px;
  font-size: 16px;
}

html[data-device]:not([data-device='desktop']) .ui-modeless-panel:has(.fv-win) .ui-modeless-titlebar-actions [data-modeless-action]::after {
  content: '';
  position: absolute;
  /* centred 44×44 whatever the border (1px, or none in the dock style) */
  top: 50%;
  left: 50%;
  width: 44px;
  height: 44px;
  transform: translate(-50%, -50%);
}
</style>
