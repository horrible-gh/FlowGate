<template>
  <!-- F116-5 (requirement 3.6, F116-3 `has_unmerged_lines`): a completed run left line branches no join card merged.
       The Canvas of the finished Flow says so ("unmerged lines"), names each line with its color and branch, and offers
       the existing branch merge for each (the line branch into the Flow branch, never pushed). A conflict leaves the
       merge attempt open for the existing resolver, as any branch merge. -->
  <section
    v-if="lines.length"
    class="unmerged-lines"
    role="status"
    data-test="designer-unmerged-lines"
  >
    <p class="unmerged-lines-title">{{ t('gui.designer.lines.unmerged.title') }}</p>
    <p class="unmerged-lines-desc">{{ t('gui.designer.lines.unmerged.desc', { count: lines.length }) }}</p>
    <ul class="unmerged-lines-list">
      <li
        v-for="line in lines"
        :key="line.lineNo"
        class="unmerged-line"
        data-test="designer-unmerged-line"
        :data-line-no="line.lineNo"
      >
        <span class="unmerged-line-swatch" :style="{ background: lineColor(line.lineNo) ?? undefined }" aria-hidden="true" />
        <span class="unmerged-line-name">{{ t('gui.designer.lines.name', { n: line.lineNo }) }}</span>
        <code class="unmerged-line-branch" :title="line.branch">{{ line.branch }}</code>
        <button
          v-if="merge"
          type="button"
          class="unmerged-line-merge"
          data-test="designer-unmerged-line-merge"
          :disabled="busy !== null"
          @click="run(line.lineNo, line.branch)"
        >{{ busy === line.lineNo ? t('gui.designer.lines.unmerged.merging') : t('gui.designer.lines.unmerged.merge') }}</button>
      </li>
    </ul>
    <p
      v-if="result"
      class="unmerged-lines-result"
      :class="`is-${result.tone}`"
      data-test="designer-unmerged-result"
      :data-kind="result.kind"
    >{{ result.text }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { lineColor } from './canvas/lineBands'
import type { LineMergeOutcome } from './centerSessionTypes'
import type { FlowGraph } from './graph/flowGraph'

const props = defineProps<{
  graph: FlowGraph
  /** Merges one unmerged line (the session's mergeUnmergedLine); absent = no merge offered. */
  merge?: ((lineNo: number) => Promise<LineMergeOutcome>) | null
}>()

const { t } = useI18n()
const busy = ref<number | null>(null)
const result = ref<{ kind: LineMergeOutcome['kind']; tone: 'success' | 'warning' | 'danger'; text: string } | null>(null)

/** The lines the completed run left unmerged (shown only once the run says it left one). */
const lines = computed(() => (props.graph.run?.hasUnmergedLines === true ? props.graph.run.unmergedLines ?? [] : []))

// Another Flow, or another run: the last merge's outcome is no longer about these lines.
watch(() => `${props.graph.flowId}/${props.graph.run?.runId ?? ''}`, () => {
  busy.value = null
  result.value = null
})

async function run(lineNo: number, branch: string) {
  if (!props.merge || busy.value !== null) return
  busy.value = lineNo
  result.value = null
  try {
    const outcome = await props.merge(lineNo)
    if (outcome.kind === 'merged') result.value = { kind: outcome.kind, tone: 'success', text: t('gui.designer.lines.unmerged.merged', { branch }) }
    else if (outcome.kind === 'conflict') {
      result.value = {
        kind: outcome.kind,
        tone: 'warning',
        text: t('gui.designer.lines.unmerged.conflict', { branch, id: outcome.mergeId ?? '-' }),
      }
    } else if (outcome.kind === 'failed') {
      result.value = { kind: outcome.kind, tone: 'danger', text: t('gui.designer.lines.unmerged.failed', { message: outcome.message || '-' }) }
    } else result.value = { kind: outcome.kind, tone: 'danger', text: t('gui.designer.lines.unmerged.unavailable') }
  } finally {
    busy.value = null
  }
}
</script>

<style scoped>
/* F116-9: a strip below the Canvas, not a box laid over it: the Canvas shrinks by its height, so it never
   covers a card. It takes at most 40% of the Canvas area (and shrinks further if the area is short); past that
   the line list scrolls first, the title, description and result stay in view. The list never shrinks below
   one row, so a [브랜치 병합] button always shows; when the strip cannot hold the texts and that row, the strip
   itself scrolls, so every text and button is still reached. */
.unmerged-lines {
  order: 1;
  display: flex;
  flex: 0 1 auto;
  flex-direction: column;
  box-sizing: border-box;
  max-height: 40%;
  min-height: 0;
  overflow-y: auto;
  margin: 0;
  padding: 8px 12px;
  border-top: 1px solid var(--fg2-status-warning-fg, #f59e0b);
  background: var(--fg2-bg);
  color: var(--fg2-text);
  font-family: var(--fg2-font);
  font-size: 12px;
}

.unmerged-lines-title {
  flex: none;
  margin: 0 0 2px;
  color: var(--fg2-status-warning-fg, #f59e0b);
  font-weight: 700;
}

.unmerged-lines-desc {
  flex: none;
  margin: 0 0 6px;
  color: var(--fg2-muted);
}

.unmerged-lines-list {
  display: flex;
  flex: 0 1 auto;
  flex-direction: column;
  gap: 4px;
  /* one row (swatch, name, branch, [브랜치 병합]) at the least: the list scrolls, it is never squeezed away. */
  min-height: 2.25em;
  margin: 0;
  padding: 0;
  overflow-y: auto;
  list-style: none;
}

.unmerged-line {
  display: flex;
  flex: none;
  align-items: center;
  gap: 6px;
  min-width: 0;
  /* the strip is as wide as the Canvas: a row keeps the box's former width, its button next to its branch. */
  max-width: 460px;
}

.unmerged-line-swatch {
  flex: none;
  width: 10px;
  height: 10px;
  border-radius: 2px;
}

.unmerged-line-name {
  flex: none;
  font-weight: 700;
}

.unmerged-line-branch {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--fg2-muted);
}

.unmerged-line-merge {
  flex: none;
  padding: 2px 8px;
  border: 1px solid var(--fg2-line-strong, var(--fg2-line));
  border-radius: 5px;
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  cursor: pointer;
}

.unmerged-line-merge:disabled {
  cursor: default;
  opacity: 0.6;
}

.unmerged-lines-result {
  flex: none;
  margin: 6px 0 0;
}

.unmerged-lines-result.is-success { color: var(--fg2-status-success-fg); }
.unmerged-lines-result.is-warning { color: var(--fg2-status-warning-fg, #f59e0b); }
.unmerged-lines-result.is-danger { color: var(--fg2-status-danger-fg); }
</style>
