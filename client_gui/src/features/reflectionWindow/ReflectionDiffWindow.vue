<template>
  <!-- the 파일 비교 window of one file (modeless; 시안 v2 ③): 반영 전 / 반영 후 side by side, each with its own [다운로드].
       The two texts are compared line by line (reflectionDiff): every line has its number, a deleted line is marked on
       the left and an added line on the right, and the line that has no twin is faced by a blank of the same height, so
       the lines that belong together are level and scroll together. A new file has an empty 반영 전, a deleted file an
       empty 반영 후. A binary file shows no text (download only); a long text is shown from its start only. Nothing
       here changes the file. -->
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
        <div v-else-if="diff" class="reflection-diff-note reflection-diff-changes" data-test="reflection-diff-changes" :data-changes="diff.changes">{{ diff.changes > 0 ? t(k('changes'), { n: diff.changes }) : t(k('no_change')) }}</div>
        <div class="reflection-diff-sides">
          <section v-for="side in sides" :key="side.key" class="reflection-diff-side" data-test="reflection-diff-side" :data-side="side.key" :data-empty="side.content.exists ? 'false' : 'true'">
            <header class="reflection-diff-side-head">
              <span class="reflection-diff-side-name">{{ t(k(side.key)) }}</span>
              <span v-if="side.content.exists && side.content.size !== null" class="reflection-diff-side-size">{{ t(k('size'), { n: side.content.size }) }}</span>
              <Button size="sm" variant="secondary" class="reflection-diff-download" :disabled="!side.content.exists" :loading="busy === side.key" :title="side.content.exists ? t(k('download_side')) : t(k('side_empty'))" :data-test="`reflection-diff-download-${side.key}`" @click="download(side.key)">⇩ {{ t(k(side.key)) }}</Button>
            </header>
            <div v-if="!side.content.exists" class="reflection-diff-empty" data-test="reflection-diff-empty">{{ side.key === 'before' ? t(k('empty_before')) : t(k('empty_after')) }}</div>
            <div v-else-if="diff" :ref="(el) => bind(side.key, el)" class="reflection-diff-text" data-test="reflection-diff-text" @scroll="sync(side.key)">
              <div class="reflection-diff-rows">
                <div v-for="(row, index) in diff.rows" :key="index" class="reflection-diff-line" :class="lineClass(cellOf(row, side.key))" data-test="reflection-diff-line" :data-mark="cellOf(row, side.key)?.mark ?? 'blank'">
                  <i class="reflection-diff-no">{{ cellOf(row, side.key)?.no ?? '' }}</i>
                  <i class="reflection-diff-sign" aria-hidden="true">{{ signOf(cellOf(row, side.key)) }}</i>
                  <span class="reflection-diff-code">{{ cellOf(row, side.key)?.text ?? '' }}</span>
                </div>
              </div>
            </div>
            <div v-else class="reflection-diff-empty" data-test="reflection-diff-no-text">{{ t(k('no_text')) }}</div>
            <div v-if="side.content.truncated" class="reflection-diff-truncated" data-test="reflection-diff-truncated">{{ t(k('truncated')) }}</div>
          </section>
        </div>
      </template>
    </div>
  </ModelessShell>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch, type ComponentPublicInstance } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import IconButton from '@/components/ui/IconButton.vue'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { reflectionFileDownload, reflectionFileRead, type ReflectionFileContent } from './reflectionApi'
import ReflectionChangeBadge from './ReflectionChangeBadge.vue'
import { reflectionDiff, type ReflectionDiffCell, type ReflectionDiffRow } from './reflectionDiff'
import { reflectionBaseName, reflectionKindKnown, type ReflectionErrorKey } from './reflectionModel'
import { closeReflectionDiffWindow, reflectionErrorOf, setReflectionDiffMinimized, type ReflectionDiffWin } from './reflectionWindows'

const props = defineProps<{ win: ReflectionDiffWin }>()

const { t } = useI18n()
const k = (key: string) => `gui.reflection_window.${key}`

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

/** "3f7c1d0 작업 커밋": the commit the file belongs to (its kind is known once the file is read). */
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

const cellOf = (row: ReflectionDiffRow, side: SideKey): ReflectionDiffCell | null => row[side]
const lineClass = (cell: ReflectionDiffCell | null): string => (cell ? `is-${cell.mark}` : 'is-blank')
const signOf = (cell: ReflectionDiffCell | null): string => (cell?.mark === 'del' ? '−' : cell?.mark === 'add' ? '+' : '')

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
.reflection-diff-changes { padding: 0 4px; font-size: 11.5px; }
.reflection-diff-sides { display: grid; flex: 1 1 auto; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 8px; min-height: 0; }
.reflection-diff-side { display: flex; flex-direction: column; gap: 4px; min-width: 0; min-height: 0; }
.reflection-diff-side-head { display: flex; align-items: center; gap: 8px; }
.reflection-diff-side-name { font-weight: 700; }
.reflection-diff-side-size { color: var(--fg2-muted); font-size: 11.5px; }
.reflection-diff-download { margin-left: auto; }
.reflection-diff-text { flex: 1 1 auto; min-height: 0; overflow: auto; border: 1px solid var(--fg2-line); border-radius: var(--fg2-control-radius); font-family: ui-monospace, monospace; font-size: 12px; tab-size: 4; }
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
.reflection-diff-empty { flex: 1 1 auto; padding: 12px 8px; border: 1px dashed var(--fg2-line-strong); border-radius: var(--fg2-control-radius); color: var(--fg2-muted); }
.reflection-diff-truncated { color: var(--fg2-muted); font-size: 11.5px; }
</style>
