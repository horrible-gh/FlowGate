<template>
  <!-- Designer Palette part (the requirement, MirageGlass 03-designer-shell right
       Palette). It owns only its own content: the category sections, the cards and the add
       dialog. The surrounding Tool Panel (Palette / Conversation / Git tabs, header, collapse, width) mounts
       it and owns all of that chrome. It never drops, places or creates a Node: it
       hands the Designer a select intent and a drag intent.
       inside the Designer a right click on a card goes to the Designer context menu with that
       card's definition (its Add card selects it only when chosen); the blank Palette is no menu target. -->
  <section class="designer-palette" data-test="designer-palette" :aria-label="t('gui.designer.palette.label')">
    <div
      v-for="(section, index) in sections"
      :key="section.category"
      class="designer-palette-section"
      data-test="designer-palette-section"
      :data-category="section.category"
    >
      <div class="designer-palette-title">
        <span class="designer-palette-title-text" data-test="designer-palette-section-title">
          {{ PALETTE_CATEGORY_GLYPHS[section.category] }} {{ t(`gui.designer.palette.categories.${section.category}`) }}
        </span>
        <!-- The one add entry point sits on the first heading, as in 03-designer-shell. -->
        <button
          v-if="index === 0"
          type="button"
          class="designer-palette-add"
          :title="t('gui.designer.palette.add')"
          :aria-label="t('gui.designer.palette.add')"
          data-test="designer-palette-add"
          @click="addOpen = true"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 5v14M5 12h14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
          </svg>
        </button>
      </div>
      <div class="designer-palette-grid" data-test="designer-palette-grid">
        <PaletteCard
          v-for="item in section.items"
          :key="item.id"
          :item="item"
          :label="labelOf(item)"
          :selected="(selectedItemId === undefined ? selectedId : selectedItemId) === item.id"
          :disabled="isDisabled(item)"
          @select="onSelect(item)"
          @dragstart="onDragStart(item, $event)"
          @contextmenu="onContext(item, $event)"
        />
      </div>
    </div>

    <PaletteAddDialog :open="addOpen" :existing="allItems" @close="addOpen = false" @add="onAdd" />
  </section>
</template>

<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import PaletteAddDialog from './PaletteAddDialog.vue'
import PaletteCard from './PaletteCard.vue'
import {
  DEFAULT_PALETTE_ITEMS,
  JOIN_CARD_LABEL_KEY,
  JOIN_PALETTE_ITEM,
  PALETTE_CATEGORY_GLYPHS,
  SUBFLOW_CARD_LABEL_KEY,
  SUBFLOW_PALETTE_ITEM,
  groupPaletteItems,
  paletteItemDefinition,
  writePaletteDragData,
  type BuiltinPaletteItem,
  type CustomPaletteItem,
  type PaletteItem,
  type PaletteItemDefinition,
} from '@/features/palette/paletteCatalog'

const props = withDefaults(
  defineProps<{
    /** Default items; 03-designer-shell's Palette unless the Designer supplies its own. */
    items?: readonly BuiltinPaletteItem[]
    selectedItemId?: string | null
    /**
     * User-defined items (v-model:custom-items). Left unbound, the Palette keeps the items
     * added in this session itself; bound, the parent owns — and may persist — the list.
     */
    customItems?: readonly CustomPaletteItem[]
    /** The inside of a subflow is shown: it takes no subflow card (one level only). */
    insideSubflow?: boolean
  }>(),
  { items: () => DEFAULT_PALETTE_ITEMS, customItems: undefined, insideSubflow: false },
)

const emit = defineEmits<{
  /** An item was selected (clicked or activated by keyboard). */
  select: [definition: PaletteItemDefinition]
  /** A Node drag started from an item; the DataTransfer also carries the definition. */
  'drag-start': [definition: PaletteItemDefinition, event: DragEvent]
  /** A user-defined item was added through the add dialog. */
  add: [item: CustomPaletteItem]
  'update:customItems': [items: CustomPaletteItem[]]
}>()

const { t } = useI18n()

const localCustomItems = ref<CustomPaletteItem[]>([])
const customList = computed<readonly CustomPaletteItem[]>(() => props.customItems ?? localCustomItems.value)
// the join card (Join) and the subflow card sit in the Control section after the default items, so they can be dragged
// or clicked like any other card. They are not DEFAULT_PALETTE_ITEMS (their list and names are checked against the server).
const controlItems = computed<BuiltinPaletteItem[]>(() =>
  [JOIN_PALETTE_ITEM, SUBFLOW_PALETTE_ITEM].filter((own) => !props.items.some((item) => item.id === own.id)),
)
const allItems = computed<PaletteItem[]>(() => [...props.items, ...controlItems.value, ...customList.value])
const isDisabled = (item: PaletteItem) => props.insideSubflow && item.id === SUBFLOW_PALETTE_ITEM.id
const sections = computed(() => groupPaletteItems(allItems.value))

const selectedId = ref<string | null>(null)
const addOpen = ref(false)

function labelOf(item: PaletteItem): string {
  if (item.custom) return item.label
  if (item.id === JOIN_PALETTE_ITEM.id) return t(JOIN_CARD_LABEL_KEY)
  if (item.id === SUBFLOW_PALETTE_ITEM.id) return t(SUBFLOW_CARD_LABEL_KEY)
  return t(`gui.designer.palette.items.${item.labelKey}`)
}

function definitionOf(item: PaletteItem): PaletteItemDefinition {
  return paletteItemDefinition(item, labelOf(item))
}

function onSelect(item: PaletteItem) {
  selectedId.value = item.id
  emit('select', definitionOf(item))
}

function onDragStart(item: PaletteItem, event: DragEvent) {
  const definition = definitionOf(item)
  if (event.dataTransfer) writePaletteDragData(event.dataTransfer, definition)
  emit('drag-start', definition, event)
}

/** the Designer context menu's Palette side, provided by the Designer Shell; null elsewhere. */
interface PaletteContextMenu {
  palette(event: MouseEvent, entry: { definition: PaletteItemDefinition; alive?: () => boolean; fallback?: HTMLElement | null }): boolean
}
const contextMenu = inject<PaletteContextMenu | null>(Symbol.for('flowgate.designer.contextMenu'), null)

/** A right click on a card: the menu only — nothing is selected until its Add card is chosen. */
function onContext(item: PaletteItem, event: MouseEvent) {
  if (!contextMenu || isDisabled(item)) return
  contextMenu.palette(event, {
    definition: definitionOf(item),
    alive: () => allItems.value.some((shown) => shown.id === item.id),
    fallback: event.currentTarget instanceof HTMLElement ? event.currentTarget : null,
  })
}

function onAdd(item: CustomPaletteItem) {
  const next = [...customList.value, item]
  if (props.customItems === undefined) localCustomItems.value = next
  addOpen.value = false
  emit('update:customItems', next)
  emit('add', item)
}
</script>

<style scoped>
.designer-palette {
  box-sizing: border-box;
  min-width: 0;
  padding: 11px;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
}

.designer-palette-title {
  display: flex;
  align-items: center;
  min-height: 24px;
  margin: 14px 2px 7px;
}

.designer-palette-section:first-child .designer-palette-title {
  margin-top: 0;
}

.designer-palette-title-text {
  min-width: 0;
  overflow: hidden;
  color: #758ca6;
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.7px;
  text-overflow: ellipsis;
  text-transform: uppercase;
  white-space: nowrap;
}

.designer-palette-add {
  display: grid;
  flex: none;
  place-items: center;
  width: 24px;
  height: 24px;
  margin-left: auto;
  padding: 0;
  border: 1px solid var(--fg2-field-line, #2b4c6b);
  border-radius: 7px;
  background: var(--fg2-btn, #10233a);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.035);
  color: var(--fg2-accent, #79aee0);
  cursor: pointer;
  transition:
    background 0.14s ease,
    border-color 0.14s ease,
    color 0.14s ease,
    transform 0.12s ease;
}

.designer-palette-add svg {
  display: block;
  width: 13px;
  height: 13px;
}

.designer-palette-add:hover {
  border-color: var(--fg2-accent, #3f6f9c);
  background: var(--fg2-hover, #163150);
  color: #d7ebff;
}

.designer-palette-add:active {
  transform: scale(0.94);
}

.designer-palette-add:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

/* Fixed-width cards that wrap like text: a wider panel never stretches a card, the next card simply takes
   the free space on the right. 135px + 7px gap + 135px fits the 278px content of the default 300px panel
   (the former two columns). A panel narrower than one card shrinks the card instead of overflowing. */
.designer-palette-grid {
  display: flex;
  flex-wrap: wrap;
  align-content: flex-start;
  gap: 7px;
}

.designer-palette-grid :deep(.palette-card) {
  flex: 0 0 135px;
  width: 135px;
  max-width: 100%;
}

/* FlowGate theme (theme.css). */
:where(:root[data-flowgate-theme]) .designer-palette-title-text { color: var(--fg2-muted); font-size: 11px; }
:where(:root[data-flowgate-theme]) .designer-palette-add { border-radius: 8px; box-shadow: none; }
:where(:root[data-flowgate-theme]) .designer-palette-add:hover { color: var(--fg2-text); }
</style>
