<template>
  <!-- F116-5 (requirement 3.8): the card's line band, drawn just above the card inside its Vue Flow node box — the
       line's color, its name (line 1 / `_02` ...) and, when the Flow has a git branch, the line's branch. Placed
       outside the card's fixed 176x108 box (absolute, so the measured card size and the Edges stay as they were).
       A plain card fed by two or more lines (a Flow drawn before the join rule) is told to become a join card under
       it. Shown only; a click goes to the card as anywhere else. -->
  <div
    v-if="line"
    class="flow-line-band"
    :class="{ 'is-head': line.head, 'is-pinned': line.pinned }"
    :style="{ '--flow-line-color': line.color }"
    data-test="designer-canvas-line-band"
    :data-line-no="line.lineNo"
    :data-branch="line.branch ?? ''"
    :title="title"
  >
    <span class="flow-line-band-name" data-test="designer-canvas-line-name">{{ name }}</span>
    <span v-if="line.suffix" class="flow-line-band-suffix">{{ line.suffix }}</span>
    <span v-if="line.branch" class="flow-line-band-branch" data-test="designer-canvas-line-branch">{{ line.branch }}</span>
  </div>
  <div
    v-if="joinCardNeeded"
    class="flow-line-join-needed"
    role="note"
    data-test="designer-canvas-join-needed"
    :title="t('gui.designer.lines.join_needed_title')"
  >{{ t('gui.designer.lines.join_needed') }}</div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { LineBandView } from './lineBands'

const props = defineProps<{
  line?: LineBandView | null
  joinCardNeeded?: boolean
}>()

const { t } = useI18n()
const name = computed(() => (props.line ? t('gui.designer.lines.name', { n: props.line.lineNo }) : ''))
const title = computed(() => {
  const line = props.line
  if (!line) return undefined
  const parts = [line.suffix ? `${name.value} (${line.suffix})` : name.value]
  if (line.branch) parts.push(t('gui.designer.lines.branch', { branch: line.branch }))
  if (line.pinned) parts.push(t('gui.designer.lines.pinned'))
  return parts.join(' · ')
})
</script>

<style scoped>
.flow-line-band {
  position: absolute;
  left: 0;
  top: -21px;
  box-sizing: border-box;
  display: flex;
  align-items: center;
  gap: 5px;
  max-width: 176px;
  height: 17px;
  padding: 0 7px 0 6px;
  border-left: 4px solid var(--flow-line-color);
  border-radius: 3px 8px 8px 3px;
  background: color-mix(in srgb, var(--flow-line-color) 26%, #0f1e31);
  color: var(--fg2-text);
  font-family: var(--fg2-font);
  font-size: 10.5px;
  line-height: 17px;
  white-space: nowrap;
  overflow: hidden;
  pointer-events: auto;
}

.flow-line-band.is-head {
  background: color-mix(in srgb, var(--flow-line-color) 42%, #0f1e31);
}

.flow-line-band-name {
  flex: none;
  font-weight: 700;
}

.flow-line-band-suffix {
  flex: none;
  color: var(--flow-line-color);
  font-weight: 700;
}

.flow-line-band-branch {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--fg2-muted);
  font-family: var(--fg2-font-mono, ui-monospace, monospace);
}

.flow-line-join-needed {
  position: absolute;
  left: 0;
  top: 112px;
  box-sizing: border-box;
  max-width: 176px;
  padding: 1px 7px;
  border: 1px dashed var(--fg2-status-warning-fg, #f59e0b);
  border-radius: 8px;
  background: color-mix(in srgb, var(--fg2-status-warning-fg, #f59e0b) 18%, #0f1e31);
  color: var(--fg2-status-warning-fg, #f59e0b);
  font-family: var(--fg2-font);
  font-size: 10.5px;
  font-weight: 700;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
