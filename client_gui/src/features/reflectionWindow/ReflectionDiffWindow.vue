<template>
  <!-- the Compare files window of one file (modeless; Mockup v2 ③): Before apply / After apply side by side, each with its own [Download].
       The two texts are compared line by line (reflectionDiff): every line has its number, a deleted line is marked on
       the left and an added line on the right, and the line that has no twin is faced by a blank of the same height, so
       the lines that belong together are level and scroll together. A new file has an empty Before apply, a deleted file an
       empty After apply. A binary file shows no text (download only); a long text is shown from its start only. Nothing
       here changes the file.
       F99-7: the window opens at the first change; ▲▼ and the marks beside the scrollbar move both sides to a change
       (also sideways, to the changed part of a long line); long unchanged stretches fold into one row that opens on click.
       Marks that would overlap beside the scrollbar are drawn as one mark, and each click on it goes to its next change. -->
  <ModelessShell
    ref="shell"
    kind-color="#8b9bb2"
    :open="true"
    :initial-x="win.x"
    :initial-y="win.y"
    :initial-width="760"
    :initial-height="480"
    :min-width="420"
    :min-height="240"
    :minimized="win.minimized"
    @update:minimized="(value: boolean) => setReflectionDiffMinimized(win.key, value)"
    @close="closeReflectionDiffWindow(win.key)"
  >
    <template #header>
      <span class="reflection-diff-heading" data-test="reflection-diff-heading">
        <ReflectionChangeBadge :type="win.file.changeType" />
        <span class="reflection-diff-path" :title="win.file.path">{{ reflectionBaseName(win.file.path) }}</span>
        <span class="reflection-diff-commit" data-test="reflection-diff-commit">{{ commitText }}</span>
        <span class="reflection-diff-readonly" data-test="reflection-diff-readonly">{{ t(k('view_only')) }}</span>
      </span>
    </template>

    <div class="reflection-diff" data-test="reflection-diff" :data-state="state" :data-file="win.file.fileId" :data-change="win.file.changeType">
      <div v-if="state === 'loading'" class="reflection-diff-note" data-test="reflection-diff-loading">{{ t(k('loading')) }}</div>
      <div v-else-if="state === 'error'" class="reflection-diff-note reflection-diff-note--danger" data-test="reflection-diff-error">
        <span>{{ t(k(`error.${errorKey}`)) }}</span>
        <IconButton :label="t(k('reload'))" :title="t(k('reload'))" variant="secondary" size="sm" data-test="reflection-diff-reload" @click="load">↻</IconButton>
      </div>
      <template v-else-if="file">
        <div v-if="actionError" class="reflection-diff-note reflection-diff-note--danger" role="alert" data-test="reflection-diff-action-error">{{ t(k(`error.${actionError}`)) }}</div>
        <div v-if="file.isBinary" class="reflection-diff-note" data-test="reflection-diff-binary">{{ t(k('binary')) }}</div>
        <div v-else-if="diff" class="reflection-diff-note reflection-diff-changes" data-test="reflection-diff-changes" :data-changes="diff.changes" :data-current="hunks.length ? current + 1 : 0">
          <span data-test="reflection-diff-position">{{ hunks.length ? t(n('position'), { i: current + 1, n: hunks.length }) : t(k('no_change')) }}</span>
          <IconButton :label="t(n('prev'))" :title="t(n('prev'))" variant="secondary" size="sm" class="reflection-diff-step" :disabled="current <= 0" data-test="reflection-diff-prev" @click="go(current - 1)">▲</IconButton>
          <IconButton :label="t(n('next'))" :title="t(n('next'))" variant="secondary" size="sm" class="reflection-diff-step" :disabled="current >= hunks.length - 1" data-test="reflection-diff-next" @click="go(current + 1)">▼</IconButton>
        </div>
        <div class="reflection-diff-sides">
          <section v-for="side in sides" :key="side.key" class="reflection-diff-side" data-test="reflection-diff-side" :data-side="side.key" :data-empty="side.content.exists ? 'false' : 'true'">
            <header class="reflection-diff-side-head">
              <span class="reflection-diff-side-name">{{ t(k(side.key)) }}</span>
              <span v-if="side.content.exists && side.content.size !== null" class="reflection-diff-side-size">{{ t(k('size'), { n: side.content.size }) }}</span>
              <Button size="sm" variant="secondary" class="reflection-diff-download" :disabled="!side.content.exists" :loading="busy === side.key" :title="side.content.exists ? t(k('download_side')) : t(k('side_empty'))" :data-test="`reflection-diff-download-${side.key}`" @click="download(side.key)">⇩ {{ t(k(side.key)) }}</Button>
            </header>
            <div v-if="!side.content.exists" class="reflection-diff-empty" data-test="reflection-diff-empty">{{ side.key === 'before' ? t(k('empty_before')) : t(k('empty_after')) }}</div>
            <div v-else-if="diff" class="reflection-diff-body">
              <div :ref="(el) => bind(side.key, el)" class="reflection-diff-text" data-test="reflection-diff-text" @scroll="sync(side.key)">
                <div class="reflection-diff-rows">
                  <template v-for="item in view" :key="item.kind === 'row' ? item.row : `fold-${item.start}`">
                    <div v-if="item.kind === 'fold'" class="reflection-diff-line reflection-diff-fold" role="button" tabindex="0" :title="t(n('expand'))" data-test="reflection-diff-fold" :data-start="item.start" :data-count="item.end - item.start" @click="expand(item.start)" @keydown.enter.prevent="expand(item.start)">
                      <i class="reflection-diff-no"></i>
                      <i class="reflection-diff-sign" aria-hidden="true">⋯</i>
                      <span class="reflection-diff-code">{{ t(n('folded'), { n: item.end - item.start }) }}</span>
                    </div>
                    <div v-else class="reflection-diff-line" :class="[lineClass(cellAt(item.row, side.key)), { 'is-current': isCurrent(item.row) }]" data-test="reflection-diff-line" :data-row="item.row" :data-mark="cellAt(item.row, side.key)?.mark ?? 'blank'">
                      <i class="reflection-diff-no">{{ cellAt(item.row, side.key)?.no ?? '' }}</i>
                      <i class="reflection-diff-sign" aria-hidden="true">{{ signOf(cellAt(item.row, side.key)) }}</i>
                      <span class="reflection-diff-code"><template v-for="(part, p) in partsOf(item.row, side.key)" :key="p"><mark v-if="part.changed" class="reflection-diff-inline" data-test="reflection-diff-inline">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
                    </div>
                  </template>
                </div>
              </div>
              <div v-if="side.key === overviewSide && hunks.length > 0" :ref="bindOverview" class="reflection-diff-overview" data-test="reflection-diff-overview" :aria-label="t(n('overview'))">
                <button v-for="group in markerGroups" :key="group.first" type="button" class="reflection-diff-marker" :class="{ 'is-current': current >= group.first && current <= group.last }" :style="{ top: `${group.top * 100}%`, height: `max(3px, ${group.size * 100}%)` }" :title="markerLabel(group)" :aria-label="markerLabel(group)" data-test="reflection-diff-marker" :data-first="group.first" :data-last="group.last" @click="go(reflectionDiffMarkerTarget(group, current))"></button>
              </div>
            </div>
            <div v-else class="reflection-diff-empty" data-test="reflection-diff-no-text">{{ t(k('no_text')) }}</div>
            <div v-if="side.content.truncated" class="reflection-diff-truncated" data-test="reflection-diff-truncated">{{ t(k('truncated')) }}</div>
            <!-- the other side keeps the same (unseen) line, so both texts are as high and scroll as far -->
            <div v-else-if="anyTruncated" class="reflection-diff-truncated is-space" aria-hidden="true" data-test="reflection-diff-truncated-space">{{ t(k('truncated')) }}</div>
          </section>
        </div>
      </template>
    </div>
  </ModelessShell>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type ComponentPublicInstance } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import IconButton from '@/components/ui/IconButton.vue'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { reflectionFileDownload, reflectionFileRead, type ReflectionFileContent } from './reflectionApi'
import ReflectionChangeBadge from './ReflectionChangeBadge.vue'
import {
  reflectionDiff,
  reflectionDiffHunks,
  reflectionDiffMarkerGroups,
  reflectionDiffMarkers,
  reflectionDiffMarkerTarget,
  reflectionDiffView,
  reflectionInlineChange,
  reflectionRevealLeft,
  type ReflectionDiffCell,
  type ReflectionDiffMarkerGroup,
  type ReflectionInlineChange,
  type ReflectionRevealPart,
} from './reflectionDiff'
import { reflectionBaseName, reflectionKindKnown, type ReflectionErrorKey } from './reflectionModel'
import { closeReflectionDiffWindow, reflectionErrorOf, setReflectionDiffMinimized, type ReflectionDiffWin } from './reflectionWindows'

const props = defineProps<{ win: ReflectionDiffWin }>()

const { t } = useI18n()
const k = (key: string) => `gui.reflection_window.${key}`
const n = (key: string) => `gui.reflection_window.diff_nav.${key}`

type SideKey = 'before' | 'after'
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
const file = ref<ReflectionFileContent | null>(null)
const state = ref<'loading' | 'ready' | 'error'>('loading')
const errorKey = ref<ReflectionErrorKey>('failed')
const actionError = ref<ReflectionErrorKey | null>(null)
const busy = ref<SideKey | null>(null)
let generation = 0

function load(): void {
  const mine = ++generation
  state.value = 'loading'
  const { card } = props.win
  reflectionFileRead(card.flowId, card.nodeKey, props.win.file.fileId).then(
    (value) => {
      if (mine !== generation) return
      file.value = value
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

const sides = computed(() => (file.value ? [{ key: 'before' as const, content: file.value.before }, { key: 'after' as const, content: file.value.after }] : []))
/** A side is cut short: its note is shown, and the other side keeps an unseen line of the same height under its text. */
const anyTruncated = computed(() => !!file.value && (file.value.before.truncated || file.value.after.truncated))

/** "3f7c1d0 Work commit": the commit the file belongs to (its kind is known once the file is read). */
const commitText = computed(() => {
  const kind = file.value?.commitKind
  return [props.win.file.commitShort, kind && reflectionKindKnown(kind) ? t(k(`kind.${kind}`)) : null].filter(Boolean).join(' ')
})

/**
 * The line-by-line comparison, when both sides can be shown as text (a side with no content is the new / deleted
 * file's: the other side is then all added / deleted lines). A binary file, or a side that is no text, has none.
 */
const diff = computed(() => {
  const value = file.value
  if (!value || value.isBinary) return null
  const textual = (side: ReflectionFileContent['before']) => !side.exists || side.text !== null
  if (!textual(value.before) || !textual(value.after) || (!value.before.exists && !value.after.exists)) return null
  return reflectionDiff(value.before.text ?? '', value.after.text ?? '')
})

const cellAt = (row: number, side: SideKey): ReflectionDiffCell | null => diff.value?.rows[row]?.[side] ?? null
const lineClass = (cell: ReflectionDiffCell | null): string => (cell ? `is-${cell.mark}` : 'is-blank')
const signOf = (cell: ReflectionDiffCell | null): string => (cell?.mark === 'del' ? '−' : cell?.mark === 'add' ? '+' : '')

// ── moving between changes ──
const hunks = computed(() => (diff.value ? reflectionDiffHunks(diff.value.rows) : []))
const expanded = ref<ReadonlySet<number>>(new Set())
const view = computed(() => (diff.value ? reflectionDiffView(diff.value.rows.length, hunks.value, expanded.value) : []))
const markers = computed(() => reflectionDiffMarkers(view.value, hunks.value))
/** The height of the strip beside the scrollbar (px), measured once it is shown; 0 until then. */
const overviewHeight = ref(0)
/** The marks as drawn: marks that would overlap at this height are one mark that steps through its changes. */
const markerGroups = computed(() => reflectionDiffMarkerGroups(markers.value, overviewHeight.value))
function markerLabel(group: ReflectionDiffMarkerGroup): string {
  if (group.first === group.last) return t(n('marker'), { i: group.first + 1 })
  return t(n('marker_group'), { first: group.first + 1, last: group.last + 1, i: reflectionDiffMarkerTarget(group, current.value) + 1 })
}
const current = ref(0)
/** The marks go beside the right-hand scrollbar (the left one when the file was deleted). */
const overviewSide = computed<SideKey>(() => (file.value && !file.value.after.exists ? 'before' : 'after'))

/** The changed part of each replaced line (a line changed as a whole gets no inner mark). */
const inline = computed(() => {
  const found = new Map<number, ReflectionInlineChange>()
  diff.value?.rows.forEach((row, index) => {
    if (row.before?.mark === 'del' && row.after?.mark === 'add') found.set(index, reflectionInlineChange(row.before.text, row.after.text))
  })
  return found
})
function partsOf(row: number, side: SideKey): Array<{ text: string; changed: boolean }> {
  const text = cellAt(row, side)?.text ?? ''
  const change = inline.value.get(row)
  if (!change) return [{ text, changed: false }]
  const end = side === 'before' ? change.beforeEnd : change.afterEnd
  if (change.start === end || (change.start === 0 && end === text.length)) return [{ text, changed: false }]
  return [
    { text: text.slice(0, change.start), changed: false },
    { text: text.slice(change.start, end), changed: true },
    { text: text.slice(end), changed: false },
  ].filter((part) => part.text !== '')
}

function isCurrent(row: number): boolean {
  const hunk = hunks.value[current.value]
  return !!hunk && row >= hunk.start && row < hunk.end
}
function expand(start: number): void {
  expanded.value = new Set([...expanded.value, start])
}
function go(index: number): void {
  if (index < 0 || index >= hunks.value.length) return
  current.value = index
  void nextTick(reveal)
}
/**
 * Both sides to the current change: a third down the pane, and sideways to the first changed part that is off screen.
 * Every marked part of every line of the change counts, on both sides — also when the change has added / deleted lines.
 * Near the end a pane stops at its own furthest scroll; should the two panes still differ there (e.g. one side only has a
 * sideways scrollbar), both stop where the nearer one could go, so the rows stay level.
 */
function reveal(): void {
  const hunk = hunks.value[current.value]
  const list = Object.values(panes)
  if (!hunk || list.length === 0) return
  let top = 0
  const parts: ReflectionRevealPart[] = []
  for (const pane of list) {
    const row = pane.querySelector<HTMLElement>(`[data-row="${hunk.start}"]`)
    if (row) top = Math.max(0, row.offsetTop - Math.round(pane.clientHeight / 3))
    pane.querySelectorAll<HTMLElement>('.is-current .reflection-diff-inline').forEach((mark) => parts.push({ left: mark.offsetLeft, width: mark.offsetWidth }))
  }
  const left = reflectionRevealLeft(parts, Math.min(...list.map((pane) => pane.clientWidth)))
  syncing = true
  for (const pane of list) {
    pane.scrollTop = top
    pane.scrollLeft = left
  }
  const reached = Math.min(...list.map((pane) => pane.scrollTop))
  for (const pane of list) if (pane.scrollTop !== reached) pane.scrollTop = reached
  requestAnimationFrame(() => { syncing = false })
}
// a newly read file: folds closed, at its first change
watch(hunks, () => {
  expanded.value = new Set()
  current.value = 0
  void nextTick(reveal)
}, { flush: 'post' })

async function download(side: SideKey): Promise<void> {
  if (busy.value) return
  busy.value = side
  actionError.value = null
  const { card } = props.win
  try {
    await reflectionFileDownload(card.flowId, card.nodeKey, props.win.file.fileId, side, `${reflectionBaseName(props.win.file.path)}.${side}`)
  } catch (failure) {
    actionError.value = reflectionErrorOf(failure)
  } finally {
    busy.value = null
  }
}

// the two texts scroll together; their rows are level (a blank faces a line that has no twin), so the same lines stay side by side
const panes: Partial<Record<SideKey, HTMLElement>> = {}
let syncing = false
function bind(side: SideKey, el: Element | ComponentPublicInstance | null): void {
  if (el instanceof HTMLElement) panes[side] = el
  else delete panes[side]
}
// the strip beside the scrollbar: its height decides which marks would overlap
let overviewEl: HTMLElement | null = null
const overviewObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => { overviewHeight.value = overviewEl?.clientHeight ?? 0 })
function bindOverview(el: Element | ComponentPublicInstance | null): void {
  const next = el instanceof HTMLElement ? el : null
  if (next === overviewEl) return
  if (overviewEl) overviewObserver?.unobserve(overviewEl)
  overviewEl = next
  if (next) overviewObserver?.observe(next)
  void nextTick(() => { overviewHeight.value = overviewEl?.clientHeight ?? 0 })
}
onBeforeUnmount(() => overviewObserver?.disconnect())
function sync(from: SideKey): void {
  if (syncing) return
  const source = panes[from]
  const target = panes[from === 'before' ? 'after' : 'before']
  if (!source || !target) return
  syncing = true
  target.scrollTop = source.scrollTop
  target.scrollLeft = source.scrollLeft
  requestAnimationFrame(() => { syncing = false })
}
</script>

<style scoped>
.reflection-diff-heading { display: inline-flex; align-items: center; gap: 8px; min-width: 0; max-width: 100%; }
.reflection-diff-path { min-width: 0; overflow: hidden; font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
.reflection-diff-commit { flex: 0 0 auto; color: var(--fg2-muted); font-family: ui-monospace, monospace; font-size: 11.5px; font-weight: 500; }
.reflection-diff-readonly { flex: 0 0 auto; padding: 0 8px; border: 1px solid var(--fg2-line-strong); border-radius: 999px; color: var(--fg2-muted); font-size: 11px; font-weight: 500; line-height: 18px; }
.reflection-diff { display: flex; flex-direction: column; gap: 8px; height: 100%; min-width: 0; font-size: 12.5px; }
.reflection-diff-note { display: flex; align-items: center; gap: 8px; padding: 8px 4px; color: var(--fg2-muted); }
.reflection-diff-note--danger { color: var(--fg2-status-danger-fg); }
.reflection-diff-changes { gap: 6px; padding: 0 4px; font-size: 11.5px; }
.reflection-diff-changes .reflection-diff-step { width: 22px; height: 22px; font-size: 10px; }
.reflection-diff-sides { display: grid; flex: 1 1 auto; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 8px; min-height: 0; }
.reflection-diff-side { display: flex; flex-direction: column; gap: 4px; min-width: 0; min-height: 0; }
.reflection-diff-side-head { display: flex; align-items: center; gap: 8px; }
.reflection-diff-side-name { font-weight: 700; }
.reflection-diff-side-size { color: var(--fg2-muted); font-size: 11.5px; }
.reflection-diff-download { margin-left: auto; }
.reflection-diff-body { display: flex; flex: 1 1 auto; gap: 3px; min-width: 0; min-height: 0; }
.reflection-diff-text { position: relative; flex: 1 1 auto; min-width: 0; min-height: 0; overflow: auto; border: 1px solid var(--fg2-line); border-radius: var(--fg2-control-radius); font-family: ui-monospace, monospace; font-size: 12px; tab-size: 4; }
.reflection-diff-rows { width: max-content; min-width: 100%; padding: 6px 0; }
/* every row has the same height (no wrapping), so the rows of the two sides stay level */
.reflection-diff-line { display: flex; height: 19px; line-height: 19px; white-space: pre; }
.reflection-diff-no { flex: 0 0 auto; width: 40px; padding-right: 8px; color: #55627c; font-style: normal; text-align: right; user-select: none; }
.reflection-diff-sign { flex: 0 0 auto; width: 14px; font-style: normal; text-align: center; user-select: none; }
.reflection-diff-code { flex: 1 0 auto; padding-right: 10px; }
.reflection-diff-line.is-del { background: rgba(224, 90, 90, 0.18); }
.reflection-diff-line.is-del .reflection-diff-sign { color: #e05a5a; }
.reflection-diff-line.is-add { background: rgba(63, 179, 127, 0.18); }
.reflection-diff-line.is-add .reflection-diff-sign { color: #3fb37f; }
.reflection-diff-line.is-blank { background: repeating-linear-gradient(135deg, transparent 0 6px, rgba(127, 139, 163, 0.1) 6px 12px); }
.reflection-diff-line.is-current { box-shadow: inset 3px 0 0 var(--fg2-focus); }
.reflection-diff-line.is-current .reflection-diff-no { color: var(--fg2-focus); font-weight: 700; }
.reflection-diff-inline { border-radius: 2px; color: inherit; }
.reflection-diff-line.is-del .reflection-diff-inline { background: rgba(224, 90, 90, 0.45); }
.reflection-diff-line.is-add .reflection-diff-inline { background: rgba(63, 179, 127, 0.45); }
.reflection-diff-fold { color: var(--fg2-muted); background: rgba(127, 139, 163, 0.08); cursor: pointer; user-select: none; }
.reflection-diff-fold:hover, .reflection-diff-fold:focus-visible { background: rgba(127, 139, 163, 0.2); outline: none; }
.reflection-diff-overview { position: relative; flex: 0 0 8px; border-radius: 4px; background: rgba(127, 139, 163, 0.12); }
.reflection-diff-marker { position: absolute; right: 0; left: 0; padding: 0; border: 0; border-radius: 2px; background: #d9a03f; cursor: pointer; }
.reflection-diff-marker.is-current { background: var(--fg2-focus); }
.reflection-diff-empty { flex: 1 1 auto; padding: 12px 8px; border: 1px dashed var(--fg2-line-strong); border-radius: var(--fg2-control-radius); color: var(--fg2-muted); }
.reflection-diff-truncated { color: var(--fg2-muted); font-size: 11.5px; }
.reflection-diff-truncated.is-space { visibility: hidden; }
</style>
