<template>
  <!-- v0.2 Flow = v0.1 group. Single click selects; double click keeps that selection and
       adds the activate/open intent (Enter activates). Opening a tab or loading the Canvas is
       the Designer's job, so nothing here touches the central workspace.
       The active (Designer-opened) state is row styling only — no badge or text
       ; ExplorerRowFrame draws it and exposes it as aria-current.
       the Flow's number (`F77`) stands ahead of its name, dimmer, in a column as wide as the
       Group's widest number, so every name starts at the same place; an archived Flow (only in an "아카이브 포함"
       tree) says 「아카이브」 after its name on top of the dimming. Hiding the number later = dropping the one span.
       A Flow with subflows has a caret, which alone folds them; its click and double click stay as above. -->
  <ExplorerRowFrame
    :class="{ 'is-archived': flow.archived }"
    :row-id="flow.id"
    :level="3"
    :label="label"
    :tooltip="fullName"
    :expandable="!!flow.subflows?.length"
    caret-only
    :expanded="expanded === true"
    :selected="selected"
    :active="active"
    test-id="project-explorer-flow"
    @select="emit('select', flow)"
    @activate="emit('activate', flow)"
    @toggle="emit('toggle', flow.id)"
  >
    <ExplorerIcon class="row-icon" :class="{ 'is-active': active }" name="flow" />
    <span
      v-if="flow.label"
      class="row-number"
      :style="labelWidth ? { minWidth: `${labelWidth}ch` } : undefined"
      data-test="project-explorer-flow-number"
    >{{ flow.label }}</span>
    <span class="row-label" data-test="project-explorer-label">{{ flow.name }}</span>
    <span v-if="flow.archived" class="row-archived" data-test="project-explorer-archived">{{ t('gui.designer.project_explorer.archived') }}</span>
    <!-- the tab's run / chat marks at the line's right end. -->
    <span v-if="activity" class="row-activity" data-test="project-explorer-flow-activity">
      <FlowRunMark v-if="activity.run" :state="activity.run" data-test="project-explorer-flow-run" :data-run-status="activity.run" />
      <FlowChatMark v-if="activity.chat" data-test="project-explorer-flow-chat" />
    </span>
    <!-- the Flow's ⋯ at the line's very end, after the marks: the same menu as a right click (shown as the Group's). -->
    <button
      type="button"
      class="row-menu"
      tabindex="-1"
      :aria-label="t('gui.designer.project_explorer.flow_menu')"
      :title="t('gui.designer.project_explorer.flow_menu')"
      aria-haspopup="menu"
      data-test="project-explorer-flow-menu"
      @click.stop="emit('menu', $event)"
      @dblclick.stop
    >⋯</button>
    <template v-if="flow.subflows?.length" #children>
      <slot />
    </template>
  </ExplorerRowFrame>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import ExplorerIcon from '@/components/explorer/ExplorerIcon.vue'
import FlowChatMark from '@/components/flow/FlowChatMark.vue'
import FlowRunMark from '@/components/flow/FlowRunMark.vue'
import ExplorerRowFrame from './ExplorerRowFrame.vue'
import type { ExplorerFlow } from './projectExplorerTree'
import type { FlowActivityMark } from './useProjectFlowActivity'

const props = defineProps<{
  flow: ExplorerFlow
  selected: boolean
  active: boolean
  /** Its subflow rows are shown. */
  expanded?: boolean
  /** The Group's widest Flow number in characters; 0 / absent = the number's own width. */
  labelWidth?: number
  /** the Flow's run / chat marks; null / absent = none. */
  activity?: FlowActivityMark | null
  /** say the marks in the row's accessible name, which otherwise hides their own names. */
  announceMarks?: boolean
}>()

const emit = defineEmits<{
  select: [flow: ExplorerFlow]
  activate: [flow: ExplorerFlow]
  toggle: [id: string]
  /** The ⋯ button was clicked (the click event, its target is the button). */
  menu: [event: MouseEvent]
}>()

const { t } = useI18n()

const fullName = computed(() => (props.flow.label ? `${props.flow.label} ${props.flow.name}` : props.flow.name))
const label = computed(() => {
  const mark = props.announceMarks ? props.activity : null
  return [
    fullName.value,
    ...(mark?.run ? [t(`gui.designer.center.tab_run.${mark.run}`)] : []),
    ...(mark?.chat ? [t('gui.designer.center.tab_chat')] : []),
  ].join(', ')
})
</script>

<style scoped>
.is-archived { opacity: 0.5; }
.row-icon {
  color: var(--fg2-cyan);
}

.row-icon.is-active {
  color: var(--fg2-blue);
}

/* Monospace, so `ch` is exactly one digit and the column lines up whatever the numbers are. */
.row-number {
  flex: none;
  font-family: var(--fg2-font-mono, ui-monospace, SFMono-Regular, Consolas, monospace);
  font-size: var(--fg2-theme-fs-xs, 11.5px);
  font-weight: 400;
  color: var(--fg2-muted-2);
  white-space: nowrap;
}

.row-label {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.row-archived {
  flex: none;
  padding: 0 5px;
  border: 1px solid var(--fg2-line);
  border-radius: 8px;
  font-size: 10.5px;
  font-weight: 400;
  line-height: 15px;
  color: var(--fg2-muted);
}

.row-activity {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}

/* A fixed cell at the very end, so the marks never move it. */
.row-menu {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  margin-left: auto;
  padding: 0;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
  visibility: hidden;
}

.row-activity + .row-menu {
  margin-left: 0;
}

.row-menu:hover {
  background: var(--fg2-field-line, rgba(255, 255, 255, 0.08));
  color: var(--fg2-text);
}

.row-menu:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

/* Hover, selection or keyboard focus of this Flow's line. */
:deep(.explorer-row:hover) > .row-menu,
:deep(.explorer-row.is-selected) > .row-menu,
.row-menu:focus-visible,
.explorer-node:focus > :deep(.explorer-row) > .row-menu {
  visibility: visible;
}

/* FlowGate theme (theme.css). */
:where(:root[data-flowgate-theme]) .row-number { font-size: 12px; }
:where(:root[data-flowgate-theme]) .row-archived { border-radius: 999px; font-size: 11px; }
</style>
