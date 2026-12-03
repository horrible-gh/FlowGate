<template>
  <!-- F116-5: under a plain card fed by two or more lines (a Flow drawn before the join rule), the note telling it to
       become a join card. Placed outside the card's fixed 176x108 box (absolute, so the measured card size and the
       Edges stay as they were). Shown only; a click goes to the card as anywhere else.
       F116: no line band any more — the Canvas writes no line name, number or branch over a card (the arrows' color
       tells the line). -->
  <div
    v-if="joinCardNeeded"
    class="flow-line-join-needed"
    role="note"
    data-test="designer-canvas-join-needed"
    :title="t('gui.designer.lines.join_needed_title')"
  >{{ t('gui.designer.lines.join_needed') }}</div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'

defineProps<{
  joinCardNeeded?: boolean
}>()

const { t } = useI18n()
</script>

<style scoped>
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
