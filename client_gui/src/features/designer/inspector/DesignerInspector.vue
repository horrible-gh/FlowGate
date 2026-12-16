<template>
  <!-- bottom Inspector Frame (v7): the common frame every Node shares.
       No Node selected: an empty area — no text, header or tabs. A Node
       selected: header (40px) + tabs (32px) fixed above a scrolling Content area — 72px before
       the content.
       `unselected` (the Designer has no work target yet) leaves only the
       bottom frame — an empty header bar, no line, no tabs and no Content.
       the one injection point of the Inspector features. The
       Frame turns the selection into an InspectorTarget and lays out registry contributions
       for the header and tab Content in `order`. The Frame knows no feature and calls no API;
       a feature's Host intent leaves as the `host` event.
       the header follows the target. When the target document's
       review status, an AI run of its Flow or its documents change on the server, the Frame asks
       for the Flow to be read again quietly (`refresh-flow`); the new selection then gives the
       header and the Canvas card the same values. The Frame keeps no copy of the server state.
       stage 2: two more header places from the registry — the kind badge part
       (`headerKind`, the first that applies) and the ⋯ menu items (`headerMenu`, in `order`).
       stage 3: every selected Node keeps the four v7 tabs. Missing data
       receives an empty state and unconnected settings a disabled state. Card slots lead the
       document tab; the card slot opens the existing document screen for full detail.
       the body element is provided to the tab parts (INSPECTOR_BODY) so a part can
       take input over the whole tab; a `fill` tab's section takes the body's
       free height.
       one more header place — the ✎ Memo part (`headerMemo`, the first that applies);
       without one the header keeps its dim, disabled ✎ Note.
       (B1): the host also carries the card title save (`save-title`, the Center column's) — the
       header edits the card's title in its title area and saves it through the host.
       the features' modeless windows hosts (`windows`) are drawn outside the selection branches, for
       as long as the Frame lives: a selection change (a click on the Canvas, another card, no card) or a tab change never
       unmounts a window; only its own close / save / cancel closes it. -->
  <section
    class="designer-inspector"
    data-test="designer-inspector"
    :data-selected="target && !unselected ? 'true' : 'false'"
    :data-unselected="unselected ? 'true' : 'false'"
    :aria-label="t('gui.designer.inspector.label')"
  >
    <div v-if="unselected" class="designer-inspector-frame" data-test="designer-inspector-frame" />
    <div v-else-if="!target" class="designer-inspector-empty" data-test="designer-inspector-empty" />
    <template v-else>
      <InspectorHeader :target="target" :card-actions="headerCardActions" @card-action="chooseHeaderCardAction">
        <template v-if="headerKind" #kind>
          <component :is="headerKind.headerKind" :key="headerKind.key" :target="target" />
        </template>
        <template v-if="headerState" #state>
          <component :is="headerState.headerState" :key="headerState.key" :target="target" />
        </template>
        <template v-if="headerMemo" #memo>
          <component :is="headerMemo.headerMemo" :key="headerMemo.key" :target="target" />
        </template>
        <template v-if="headerMetas.length" #meta>
          <component :is="entry.headerMeta" v-for="entry in headerMetas" :key="entry.key" :target="target" />
        </template>
        <template v-if="headerActions.length" #actions>
          <component :is="entry.headerAction" v-for="entry in headerActions" :key="entry.key" :target="target" />
        </template>
        <template v-if="headerMenus.length" #menu="{ close }">
          <component :is="entry.headerMenu" v-for="entry in headerMenus" :key="entry.key" :target="target" :close="close" />
        </template>
      </InspectorHeader>
      <component :is="headerMemo?.headerPanel" v-if="headerMemo?.headerPanel" :target="target" />
      <template v-if="tabs.length">
        <Tabs
          class="designer-inspector-tabs"
          data-test="designer-inspector-tabs"
          :style="tabStripStyle"
          :tabs="tabItems"
          :model-value="activeTab"
          :aria-label="t('gui.designer.inspector.tabs_label')"
          @update:model-value="selectTab"
        />
        <div ref="bodyElement" class="designer-inspector-body" role="tabpanel" data-test="designer-inspector-body" :data-tab="activeTab">
          <div
            v-for="entry in tabContent"
            :key="entry.key"
            class="designer-inspector-section"
            :class="{ 'is-fill': entry.tab!.fill }"
            data-test="designer-inspector-section"
            :data-key="entry.key"
            :data-fill="entry.tab!.fill ? 'true' : undefined"
          >
            <component :is="entry.tab!.component" :target="target" />
          </div>
          <div
            v-if="!tabContent.length"
            class="designer-inspector-tab-state"
            data-test="designer-inspector-tab-state"
            :data-state="activeTab === 'settings' ? 'disabled' : 'empty'"
          >
            <EmptyState v-if="emptyTabMessage" compact :title="emptyTabMessage" />
          </div>
        </div>
      </template>
    </template>
    <component :is="entry.windows" v-for="entry in windowHosts" :key="entry.key" :target="windowTarget" />
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, provide, ref, toRaw, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import EmptyState from '../../../components/ui/EmptyState.vue'
import Tabs, { type TabItem } from '../../../components/ui/Tabs.vue'
import type { FlowGraphSelection } from '../center/graph/flowGraph'
import InspectorHeader from './InspectorHeader.vue'
import { INSPECTOR_BODY, INSPECTOR_HOST, INSPECTOR_SELECTION, type InspectorHost, type InspectorHostIntent } from './inspectorHost'
import {
  contributionsFor,
  inspectorRegistry,
  installInspectorMessages,
  registrationApplies,
  type InspectorRegistry,
} from './inspectorRegistry'
import {
  DEFAULT_INSPECTOR_TAB,
  INSPECTOR_CONDITIONAL_TABS,
  INSPECTOR_TABS,
  INSPECTOR_TAB_GAP,
  INSPECTOR_TAB_MIN_WIDTH,
  INSPECTOR_TAB_STRIP_PADDING_X,
   resolveInspectorTab,
  type InspectorTabKey,
} from './inspectorTabs'
import { inspectorSettingsKind, toInspectorTarget, withWrittenCardLines, type NodeTitleSaveOutcome } from './inspectorTarget'
import {
  cardLinesWritten,
  forgetDocumentIo,
  leaveDocumentIo,
  noteWorkPlanOpener,
  provideDocumentRefusals,
  documentRefusalOf,
  DOCUMENT_UPDATE,
  provideWorkPlanCardRun,
  provideWorkPlanFlowRunLock,
  setWorkPlanEditOpener,
  settleCardLinesWritten,
  workPlanOpener,
  type WorkPlanCardRun,
  type WorkPlanFlowRunLock,
} from './openDocument'
import { useInspectorEvents } from './useInspectorResource'

const props = withDefaults(
  defineProps<{
    /** The selected Node with its Flow and project (Center session), or null when nothing is selected. */
    selection: FlowGraphSelection | null
    /** The Designer has no work target yet: frame only. */
    unselected?: boolean
    /** The feature registry; tests swap in a fixture registry. */
    registry?: InspectorRegistry
    /** saves a card's own title (the session's); null = no title edit opens. */
    saveTitle?: ((flowId: string, nodeKey: string, raw: string) => Promise<NodeTitleSaveOutcome>) | null
    /** whether a write to the Flow may go now (the session's archive answer); null = not checked here. */
    flowWritable?: ((flowId: string) => boolean | Promise<boolean>) | null
    /**
     * any Flow's run lock as the Center session knows it now (its run marks); null = only
     * the selection tells it (its own Flow; any other Flow is not confirmed).
     */
    flowRunLock?: WorkPlanFlowRunLock | null
    /**
     * any shown card's latest node run as the Center session knows it now; null = only the selection
     * tells it (its own card).
     */
    cardRun?: WorkPlanCardRun | null
    /** the card's Discard… / Undo discard items now (the Center session's card menu); null = none. */
    cardActions?: ((flowId: string, nodeKey: string) => readonly { readonly key: string; readonly disabled: boolean; readonly reason: string | null }[]) | null
    /** choosing one of them. */
    chooseCardAction?: ((flowId: string, nodeKey: string, key: 'discard' | 'discard_cancel') => void) | null
    /**
     * a request to show one tab of one card (the Canvas card's merge conflict, a notification's [Open],
     * the Git panel's [카드로 이동]); a new `seq` is a new request. Taken once the card is the target and the tab is shown.
     */
  }>(),
  { unselected: false, registry: () => inspectorRegistry, saveTitle: null, flowWritable: null, flowRunLock: null, cardRun: null, cardActions: null, chooseCardAction: null },
)

const emit = defineEmits<{ host: [intent: InspectorHostIntent] }>()

// The global composer: feature strings are merged into it before any feature part renders.
const i18n = useI18n({ useScope: 'global' })
const { t } = i18n
// The registry is fixed for the Frame's life (the static collection, or a test fixture); its
// parts are rendered as given, never through a reactive proxy.
const registry = toRaw(props.registry)
installInspectorMessages(i18n, registry)

const host: InspectorHost = {
  request: (intent) => emit('host', intent),
  get saveTitle() {
    return props.saveTitle ?? undefined
  },
  get flowWritable() {
    return props.flowWritable ?? undefined
  },
}
provide(INSPECTOR_HOST, host)

// the tab Content element, for parts that take input over the whole tab.
const bodyElement = ref<HTMLElement | null>(null)
provide(INSPECTOR_BODY, { element: bodyElement })

// a card line written from here ([작성]) stands for the card's line until the Canvas read
// shows its document; every read shown settles them (and opens a document a refused [작성] waits for).
const readTarget = computed(() => toInspectorTarget(props.selection))
const target = computed(() => withWrittenCardLines(readTarget.value, cardLinesWritten(readTarget.value)))
// The server's refusals of the card's document permissions, shared with every editing entry point below (documentRefusals.ts).
provideDocumentRefusals(() => props.selection?.projectId ?? null)
// The shown target for the parts, also between their tabs; null once
// the Frame ends. The Frame still knows no feature: a part decides what the selection means for it.
const frameAlive = ref(true)
provide(INSPECTOR_SELECTION, {
  get target() {
    return frameAlive.value && !props.unselected ? target.value : null
  },
})
onBeforeUnmount(() => {
  frameAlive.value = false
})
// and the shown target's read-only verdict for the work plan windows of its Flow.
watch(
  readTarget,
  (current) => {
    settleCardLinesWritten(current)
    noteWorkPlanOpener(current)
  },
  { immediate: true },
)
// an open work plan window follows its own Flow's run lock whatever is selected — no
// card, another card or another Flow. Read from the session while the Frame lives; once it ends nothing tells it and
// the windows stay locked.
onBeforeUnmount(
  provideWorkPlanFlowRunLock((flowId) => {
    if (props.flowRunLock) return props.flowRunLock(flowId)
    const current = readTarget.value
    return current?.flowId === flowId ? (current.editLock ?? null) : 'unknown'
  }),
)
// and the WP card of a plan window its latest node run, also when another card or Flow is selected
// (the selected card's own read when the session tells none).
onBeforeUnmount(
  provideWorkPlanCardRun((flowId, nodeKey) => {
    if (props.cardRun) return props.cardRun(flowId, nodeKey)
    const current = readTarget.value
    if (current?.flowId !== flowId || current.nodeId !== nodeKey) return null
    return {
      status: current.nodeRun?.status ?? null,
      resultDocId: current.nodeRun?.resultDocId ?? null,
      runningExecutionCount: current.nodeRun?.runningExecutionCount ?? 0,
      lineDocId: current.cardDocuments.find((line) => line.slot === 'plan')?.docId ?? null,
    }
  }),
)
// a work plan window the document [업로드] asks for (its JSON import) gets the same opener as the
// Work plan line's: the Flow's verdict and, after a save, this host's read of the Flow's Canvas.
// For a rejection, and the server's refusal of `project.document.update` for THE DOCUMENT'S project (the one
// the upload asked with, not the selected card's), so a view-only person's window is locked with the reason from here too.
onBeforeUnmount(setWorkPlanEditOpener((_docId, flowId, projectId) =>
  workPlanOpener(flowId, host, () => documentRefusalOf(projectId, DOCUMENT_UPDATE, (key, params) => t(key, params ?? {}))),
))

/** Server events after which the header (the selected Flow's Canvas read) may be out of date. */
const HEADER_REFRESH_EVENTS = ['doc_review_status_changed', 'ai_invoke_finished', 'document_explorer_refresh'] as const

// A reconnect is left to the Canvas, which reads every open Flow again on its own.
useInspectorEvents(() => (props.unselected ? null : target.value), {
  events: HEADER_REFRESH_EVENTS,
  resync: false,
  changed: () => emit('host', { kind: 'refresh-flow' }),
})

// A local document save sends no server event. Read the selected card's stored lines again,
// including an instruction whose document differs from the Node's bound result document.
function onDocumentContentChanged(event: Event): void {
  const docId = (event as CustomEvent<{ doc_id?: string | null }>).detail?.doc_id
  const current = props.unselected ? null : target.value
  if (!docId || !current) return
  if (current.docId !== docId && !current.cardDocuments.some((line) => line.docId === docId)) return
  emit('host', { kind: 'refresh-flow', flowId: current.flowId })
}

onMounted(() => window.addEventListener('fg:document_content_changed', onDocumentContentChanged))
onBeforeUnmount(() => window.removeEventListener('fg:document_content_changed', onDocumentContentChanged))

// the Frame lives as long as the Designer — its end is the Designer's end for the document
// upload / download (uploads of this Designer end quietly); another project forgets the buttons' document state.
let lastIoProject: string | null = null
watch(
  () => readTarget.value?.projectId ?? null,
  (project) => {
    if (project === null) return
    if (lastIoProject !== null && project !== lastIoProject) forgetDocumentIo()
    lastIoProject = project
  },
  { immediate: true },
)
onBeforeUnmount(leaveDocumentIo)

const contributions = computed(() => contributionsFor(registry, target.value))
// every windows host of the registry, whatever applies to the selection; each hears the selection.
const windowHosts = registry.entries.filter((entry) => entry.windows)
const windowTarget = computed(() => (props.unselected ? null : target.value))
const headerMetas = computed(() => contributions.value.filter((entry) => entry.headerMeta))
const headerActions = computed(() => contributions.value.filter((entry) => entry.headerAction))
const headerKind = computed(() => contributions.value.find((entry) => entry.headerKind) ?? null)
const headerMenus = computed(() => contributions.value.filter((entry) => entry.headerMenu))
// the selected card's Discard… / Undo discard in the ⋯ menu (only while the card is the target and writable).
type CardAction = { readonly key: 'discard' | 'discard_cancel'; readonly disabled: boolean; readonly reason: string | null }
const headerCardActions = computed<CardAction[]>(() => {
  const current = props.unselected ? null : target.value
  if (!current || !props.cardActions || !('flowId' in current) || !current.flowId || !current.nodeId) return []
  return props.cardActions(current.flowId, current.nodeId)
    .filter((item): item is CardAction => item.key === 'discard' || item.key === 'discard_cancel')
})
function chooseHeaderCardAction(key: 'discard' | 'discard_cancel') {
  const current = target.value
  if (current && 'flowId' in current && current.flowId && current.nodeId) props.chooseCardAction?.(current.flowId, current.nodeId, key)
}
const headerState = computed(() => contributions.value.find((entry) => entry.headerState && (!entry.headerStateApplies || (target.value && entry.headerStateApplies(target.value)))) ?? null)
const headerMemo = computed(() => contributions.value.find((entry) => entry.headerMemo) ?? null)

const tabs = computed(() => {
  if (!target.value || props.unselected) return []
  // A Confirm card (check settings) shows the settings tab only; its documents and Q&A tabs are not drawn.
  if (inspectorSettingsKind(target.value) === 'check') return ['settings'] as InspectorTabKey[]
  // A command card (Run) has no run settings and no AI: the documents tab (its Command · Run log lines) and Q&A only.
  if (target.value.nodeType === 'exec') return ['documents', 'qna'] as InspectorTabKey[]
  const requirement = ['R', 'B'].includes(target.value.cardDocType ?? '')
  return INSPECTOR_TABS.filter(key => {
    if (key === 'ai' || (key === 'settings' && requirement)) {
      return contributions.value.some(entry => entry.tab?.key === key)
    }
    // a conditional tab (merge · conflict) only while a contribution to it is visible.
    if (INSPECTOR_CONDITIONAL_TABS.includes(key)) {
      return contributions.value.some(entry => entry.tab?.key === key && tabVisible(entry))
    }
    return true
  })
})

// one visibility / tone supplier per registration, set up once like the tab numbers; each sees the
// target only while its registration applies.
const scopedTarget = (entry: (typeof registry.entries)[number]) =>
  computed(() => (target.value && registrationApplies(entry, target.value) ? target.value : null))
const tabVisibles = registry.entries.flatMap((entry) => (entry.tab?.visible ? [{ entry, visible: entry.tab.visible(scopedTarget(entry)) }] : []))
const tabTones = registry.entries.flatMap((entry) => (entry.tab?.tone ? [{ entry, tab: entry.tab.key, tone: entry.tab.tone(scopedTarget(entry)) }] : []))

function tabVisible(entry: (typeof registry.entries)[number]): boolean {
  const supplier = tabVisibles.find((item) => item.entry === entry)
  return supplier ? supplier.visible.value : true
}

function tabTone(key: InspectorTabKey): string | null {
  const supplier = tabTones.find((item) => item.tab === key && contributions.value.includes(item.entry))
  return supplier?.tone.value ?? null
}

// One tab number supplier per registration, set up once; each sees the target only while its
// registration applies to it (D#1 §5.2: at most one supplier per tab).
const tabCounts = registry.entries.flatMap((entry) => {
  if (!entry.tab?.count) return []
  const scoped = computed(() => (target.value && registrationApplies(entry, target.value) ? target.value : null))
  return [{ entry, tab: entry.tab.key, count: entry.tab.count(scoped) }]
})

function tabCount(key: InspectorTabKey): number | string | null {
  const supplier = tabCounts.find((item) => item.tab === key && contributions.value.includes(item.entry))
  return supplier?.count.value ?? null
}

const tabItems = computed<TabItem[]>(() =>
  tabs.value.map((key) => {
    const label = t(`gui.designer.inspector.tabs.${key}`)
    const count = tabCount(key)
    return { key, label: count === null ? label : `${label} (${count})`, tone: tabTone(key) }
  }),
)

// Kept across Node changes and while nothing is selected (v7).
const selectedTab = ref<InspectorTabKey>(DEFAULT_INSPECTOR_TAB)

const activeTab = computed(() => resolveInspectorTab(selectedTab.value, tabs.value))
watch(tabs, available => { selectedTab.value = resolveInspectorTab(selectedTab.value, available) })

const tabContent = computed(() => {
  const entries = contributions.value.filter((entry) => entry.tab?.key === activeTab.value && tabVisible(entry))
  // Card slots already open the bound document. Do not repeat its v0.1 metadata beneath them.
  return activeTab.value === 'documents' && entries.some((entry) => entry.key !== 'documents')
    ? entries.filter((entry) => entry.key !== 'documents')
    : entries
})
const emptyTabMessage = computed(() => {
  // (CH): Q&A of a Node without a document is an empty
  // area — no "no linked document" sentence.
  if (!target.value?.docId && activeTab.value === 'qna') return ''
  // (CH): every card with settings has its form now (a Graph card, just placed
  // or done); a Node with none (a work plan card, a v0.1 document outside the sequence) keeps an empty
  // settings area — no "why not" sentence (including the reason that a Node is not part of a v0.1 stage).
  if (activeTab.value === 'settings') return ''
  return t('gui.designer.inspector.pane.empty')
})

// Strip geometry comes from the tab rules so the Shell's minimum Inspector width and the CSS agree.
const tabStripStyle = {
  gap: `${INSPECTOR_TAB_GAP}px`,
  paddingLeft: `${INSPECTOR_TAB_STRIP_PADDING_X}px`,
  paddingRight: `${INSPECTOR_TAB_STRIP_PADDING_X}px`,
  '--inspector-tab-min-width': `${INSPECTOR_TAB_MIN_WIDTH}px`,
}

function selectTab(key: string) {
  selectedTab.value = resolveInspectorTab(key as InspectorTabKey, tabs.value)
}

</script>

<style scoped>
.designer-inspector {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: #091624;
}

.designer-inspector-frame {
  flex: 0 0 48px;
  height: 48px;
  border-bottom: 1px solid var(--fg2-line);
  background: #0c1b2d;
}

.designer-inspector-empty {
  flex: 1 1 auto;
}

/* The shared Tabs primitive, sized to the v7 32px tab row. Gap and side padding come from
   tabStripStyle. The strip never wraps or scrolls: on a narrow Inspector every tab shrinks to
   --inspector-tab-min-width and ellipsises its label, so all tabs stay visible and clickable. */
.designer-inspector-tabs {
  flex: 0 0 32px;
  flex-wrap: nowrap;
  align-items: flex-end;
  box-sizing: border-box;
  height: 32px;
  min-width: 0;
  overflow: hidden;
  background: #0a1828;
}

.designer-inspector-tabs :deep(.ui-tab) {
  flex: 0 1 auto;
  box-sizing: border-box;
  min-width: var(--inspector-tab-min-width);
  height: 28px;
  overflow: hidden;
  padding: 0 12px;
  border-radius: 5px 5px 0 0;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.designer-inspector-tabs :deep(.ui-tab:hover:not(:disabled)) {
  background: #10233b;
}

.designer-inspector-tabs :deep(.ui-tab.is-active) {
  background: #10243e;
}

/* a coloured tab label — blue: progress only; red: a person must choose. */
.designer-inspector-tabs :deep(.ui-tab[data-tone="info"]) {
  color: #7cc0ff;
  font-weight: 700;
}

.designer-inspector-tabs :deep(.ui-tab[data-tone="danger"]) {
  color: #ff96a6;
  font-weight: 700;
}

/* mockup v7: the coloured tab is underlined in its own colour when selected (not the default blue). */
.designer-inspector-tabs :deep(.ui-tab.is-active[data-tone="info"]) {
  border-bottom-color: #7cc0ff;
}

.designer-inspector-tabs :deep(.ui-tab.is-active[data-tone="danger"]) {
  border-bottom-color: #ff96a6;
}

.designer-inspector-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: 12px 14px;
}

.designer-inspector-section + .designer-inspector-section {
  margin-top: 12px;
}

/* A `fill` tab: its part grows to the bottom of the body's content box. */
.designer-inspector-section.is-fill {
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  min-height: 100%;
}

.designer-inspector-tab-state {
  min-width: 0;
}


.designer-inspector-body :deep(.inspector-work-plan-details),
.designer-inspector-body :deep(.inspector-test-spec-details),
.designer-inspector-body :deep(.inspector-check-details) {
  min-width: 0;
}

.designer-inspector-body :deep(.inspector-work-plan-details summary),
.designer-inspector-body :deep(.inspector-test-spec-details summary),
.designer-inspector-body :deep(.inspector-check-details summary) {
  color: var(--fg2-muted);
  font-size: 11.5px;
  cursor: pointer;
}

.designer-inspector-body :deep(.inspector-work-plan-details[open] summary),
.designer-inspector-body :deep(.inspector-test-spec-details[open] summary),
.designer-inspector-body :deep(.inspector-check-details[open] summary) {
  margin-bottom: 10px;
}
</style>
