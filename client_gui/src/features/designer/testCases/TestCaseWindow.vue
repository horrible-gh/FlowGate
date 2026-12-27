<template>
  <ModelessShell ref="shell" kind-color="#f0a23a" :open="true" :title="[t(k('title')), flowLabel].filter(Boolean).join(' · ')" :minimized="minimized"
    :initial-x="place.x" :initial-y="place.y" :initial-width="place.width" :initial-height="place.height" :min-width="420" :min-height="260"
    :close-on-escape="false" :close-disabled="saving" @update:minimized="emit('update:minimized', $event)" @close="emit('close')">
    <template #header><span class="heading">{{ t(k('title')) }}<small>{{ flowLabel }}</small></span></template>
    <template #actions>
      <span class="window-actions" @mousedown.stop>
        <Button size="sm" :disabled="!writable" data-test="test-case-group-add" @click="addGroup([])">{{ t(k('add_group')) }}</Button>
        <Button size="sm" :disabled="!writable || saving" data-test="test-case-add" @click="addCase">{{ t(k('add_case')) }}</Button>
      </span>
    </template>
    <div ref="root" class="cases" data-test="test-case-window" :data-status="status">
      <InspectorPaneState v-if="status !== 'ready'" class="state" :state="status" :retryable="status === 'error'" @retry="load" />
      <template v-else>
        <div class="panes">
          <div class="groups" data-test="test-case-groups">
            <button type="button" class="group" :class="{ on: view === 'all' }" data-test="test-case-view" data-view="all" @click="choose('all')"><b>{{ t(k('all')) }}</b><span>{{ list.cases.length }}</span></button>
            <template v-for="group in list.groups" :key="group.groupId">
              <div v-if="naming?.groupId === group.groupId" class="group-line editing">
                <input ref="nameInput" v-model="naming.name" class="group-name" :aria-label="t(k('group_name'))" data-test="test-case-group-name" @keydown.enter="onNameEnter">
                <button type="button" class="icon" :title="t(k('save'))" :aria-label="t(k('save'))" data-test="test-case-group-save" @click="saveName"><TestCaseIcon name="save" /></button>
                <button type="button" class="icon danger" :title="t(k('delete_group'))" :aria-label="t(k('delete_group'))" data-test="test-case-group-delete" @click="deleteGroup(group.groupId)"><TestCaseIcon name="delete" /></button>
              </div>
              <div v-else class="group-line">
                <button type="button" class="group" :class="{ on: view === groupView(group.groupId) }" :title="group.name" data-test="test-case-view" :data-view="groupView(group.groupId)" @click="choose(groupView(group.groupId))"><b>{{ group.name }}</b><span>{{ countOf(group.groupId) }}</span></button>
                <button type="button" class="icon" :disabled="!writable" :title="t(k('edit'))" :aria-label="t(k('edit_group'))" data-test="test-case-group-edit" @click="startNaming(group)"><TestCaseIcon name="edit" /></button>
              </div>
            </template>
            <button type="button" class="group" :class="{ on: view === 'none' }" data-test="test-case-view" data-view="none" @click="choose('none')"><b>{{ t(k('no_group')) }}</b><span>{{ countOf(null) }}</span></button>
          </div>
          <div ref="listArea" class="list">
            <table>
              <thead><tr>
                <th><button type="button" role="checkbox" class="box" :class="{ on: allPicked }" :aria-checked="allPicked" :aria-label="t(k('check_all'))" :disabled="!writable || !free.length" data-test="test-case-check-all" @click="pickAll" /></th>
                <th class="wide">{{ t(k('case_title')) }}</th><th />
              </tr></thead>
              <tbody>
                <tr v-for="row in rows" :key="row.key" :class="{ picked: isPicked(row) }" data-test="test-case-row" :data-key="row.key">
                  <td><button type="button" role="checkbox" class="box" :class="{ on: isIn(row) || isPicked(row) }" :aria-checked="isIn(row) || isPicked(row)" :aria-label="t(k('check'))" :disabled="!writable || isIn(row)" data-test="test-case-check" @click="pick(row)" /></td>
                  <td class="title" :title="row.title" data-test="test-case-title"><div>{{ row.title }}</div></td>
                  <td><div class="row-buttons">
                    <span class="anchor">
                      <button type="button" class="icon cards" :class="{ on: isMenu('cards', row.key) }" :disabled="!row.cards.length" :title="t(k('cards'))" :aria-label="`${t(k('cards'))} ${row.cards.length}`" :aria-expanded="isMenu('cards', row.key)"
                        data-test="test-case-cards" @click="openMenu('cards', row.key, $event)"><TestCaseIcon name="cards" />{{ row.cards.length || '' }}</button>
                      <span v-if="isMenu('cards', row.key)" class="menu right numbers" :class="{ up: menu?.up, many: row.cards.length > 20 }" :style="{ '--columns': Math.min(5, row.cards.length) }" data-test="test-case-card-menu">
                        <button v-for="user in row.cards" :key="user.caseId || user.nodeKey" type="button" :disabled="saving" :title="user.cardTitle" data-test="test-case-card" @click="emit('open-card', user.nodeKey)">#{{ user.cardNo }}</button>
                      </span>
                    </span>
                    <span class="anchor">
                      <button type="button" class="icon" :class="{ on: isMenu('group', row.key) }" :disabled="!writable" :title="t(k('group'))" :aria-label="t(k('group'))" :aria-expanded="isMenu('group', row.key)"
                        data-test="test-case-group" @click="openMenu('group', row.key, $event)"><TestCaseIcon name="group" /></button>
                      <TestCaseGroupMenu v-if="isMenu('group', row.key)" class="menu right" :class="{ up: menu?.up }" :groups="list.groups" :current="row.groupId"
                        @choose="moveCase(row, $event)" @create="addGroup([row], true)" />
                    </span>
                    <button type="button" class="icon" :disabled="saving" :title="t(k('edit'))" :aria-label="t(k('edit'))" data-test="test-case-edit" @click="editCase(row)"><TestCaseIcon name="edit" /></button>
                  </div></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <InspectorReason v-if="refusal !== null" class="refusal" tone="danger" :text="refusalText" data-test="test-case-refusal" />
        <div class="bar">
          <span class="anchor first">
            <Button size="sm" :disabled="!writable || !picked.length" :aria-expanded="isMenu('picks', '')" data-test="test-case-group-picks" @click="openMenu('picks', '', $event)">{{ t(k('group')) }} ▾</Button>
            <TestCaseGroupMenu v-if="isMenu('picks', '')" class="menu left up" :groups="list.groups" @choose="movePicks" @create="addGroup(picked)" />
          </span>
          <Button v-if="card" size="sm" variant="primary" :disabled="!puttable" :loading="putting" data-test="test-case-put" @click="put">{{ t(k('put'), { card: card.label }) }} {{ picked.length || '' }}</Button>
        </div>
      </template>
    </div>
    <TestCaseEditWindow v-if="editing" :key="editing.id" :flow-id="flowId" :known="editing.known" :row="editedRow" :new-title="t(k('new_case'))"
      :new-group="editing.groupId" :group-name="editedGroupName" :read-only="readOnly || putting" :written="onWritten" @busy="onBusy" @close="editing = null" />
  </ModelessShell>
</template>
<script setup lang="ts">
// The test cases of a Flow: its groups on the left, the chosen group's cases on the right. A case is moved between groups,
// edited, and — when a scenario window opened this — put in that window's card.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Button from '@/components/ui/Button.vue'
import InspectorPaneState from '@/components/inspector/InspectorPaneState.vue'
import InspectorReason from '@/components/inspector/InspectorReason.vue'
import {
  flowTestCaseAssign, flowTestCaseGroupAdd, flowTestCaseGroupRemove, flowTestCaseGroupRename, flowTestCasePut,
  type FlowTestCaseGroup, type FlowTestCaseRow,
} from '@/features/document'
import type { TestCasePutCard } from '../inspector/features/testSpec/testCardSession'
import { reloadFlowScenarios } from '../inspector/features/testSpec/windows/scenarioWindowModel'
import TestCaseEditWindow from './TestCaseEditWindow.vue'
import TestCaseGroupMenu from './TestCaseGroupMenu.vue'
import TestCaseIcon from './TestCaseIcon.vue'
import { caseIn, casesOf, freeGroupName, groupView, inCard, opensUp, picksAfterRead, viewAfterRead, viewGroup, windowPlace, type RememberedCase, type TestCaseView } from './testCaseModel'
import { useFlowTestCases } from './useFlowTestCases'

const props = defineProps<{ flowId: string; flowLabel: string; card: TestCasePutCard | null; readOnly: boolean; minimized: boolean }>()
const emit = defineEmits<{
  close: []; 'update:minimized': [value: boolean]; 'open-card': [nodeKey: string]
  /** A case is being saved or deleted: until that ends, this window is not to be closed or replaced. */
  busy: [value: boolean]
}>()
const { t } = useI18n()
const k = (key: string) => `gui.designer.test_cases.${key}`
const place = windowPlace(props.card ? 560 : 300, props.card ? 214 : 176, 1000, 630, { width: window.innerWidth, height: window.innerHeight })
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)

const view = ref<TestCaseView>('all')
const picks = shallowRef<RememberedCase[]>([])
const editing = shallowRef<{ id: number; known: RememberedCase | null; groupId: string | null } | null>(null)
const naming = ref<{ groupId: string; name: string } | null>(null)
const { status, list, refusal, load, write } = useFlowTestCases(() => props.flowId, (read) => {
  view.value = viewAfterRead(view.value, read)
  picks.value = picksAfterRead(picks.value, read.cases)
  if (naming.value && !read.groups.some((group) => group.groupId === naming.value?.groupId)) naming.value = null
  menu.value = null
})
void load()

const writable = computed(() => !props.readOnly && status.value === 'ready')
const rows = computed(() => casesOf(list.value.cases, view.value))
const countOf = (groupId: string | null) => list.value.cases.filter((row) => row.groupId === groupId).length
const isIn = (row: FlowTestCaseRow) => inCard(row, props.card?.nodeKey)
const isPicked = (row: FlowTestCaseRow) => !isIn(row) && picks.value.some((pick) => pick.key === row.key)
/** The shown cases that can be checked: a case the card already has is in it for good. */
const free = computed(() => rows.value.filter((row) => !isIn(row)))
const allPicked = computed(() => free.value.length > 0 && free.value.every(isPicked))
/** Every checked case, whichever group is shown now. */
const picked = computed(() => list.value.cases.filter(isPicked))
const refusalText = computed(() => [t('gui.inspector.testSpec.guard.save_failed'), refusal.value].filter(Boolean).join(' · '))

function pick(row: FlowTestCaseRow) {
  picks.value = isPicked(row) ? picks.value.filter((known) => known.key !== row.key) : [...picks.value, { key: row.key, title: row.title }]
}
function pickAll() {
  const keys = new Set(free.value.map((row) => row.key)), all = allPicked.value
  const others = picks.value.filter((known) => !keys.has(known.key))
  picks.value = all ? others : [...others, ...free.value.map((row) => ({ key: row.key, title: row.title }))]
}

// ── Menus: one at a time; a press outside closes it. ──
type MenuKind = 'cards' | 'group' | 'picks'
const menu = ref<{ kind: MenuKind; key: string; up: boolean } | null>(null)
const listArea = ref<HTMLElement | null>(null)
const root = ref<HTMLElement | null>(null)
const MENU_HEIGHT = 180
const isMenu = (kind: MenuKind, key: string) => menu.value?.kind === kind && menu.value.key === key
function openMenu(kind: MenuKind, key: string, event: MouseEvent) {
  if (isMenu(kind, key)) { menu.value = null; return }
  const button = (event.currentTarget as HTMLElement).getBoundingClientRect(), area = listArea.value?.getBoundingClientRect()
  menu.value = { kind, key, up: !!area && opensUp(button, area, MENU_HEIGHT) }
}
function onPointerDown(event: Event) {
  const target = event.target as Element | null
  if (menu.value && !(target?.closest?.('.anchor') && root.value?.contains(target))) menu.value = null
}
onMounted(() => document.addEventListener('pointerdown', onPointerDown))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onPointerDown))

// ── Groups ──
function choose(next: TestCaseView) { view.value = next; menu.value = null; naming.value = null }
const nameInput = ref<HTMLInputElement[]>([])
async function startNaming(group: FlowTestCaseGroup) {
  menu.value = null
  naming.value = { groupId: group.groupId, name: group.name }
  await nextTick()
  nameInput.value[0]?.focus()
  nameInput.value[0]?.select()
}
/** Enter saves the name, but not the Enter that ends a composed character. */
function onNameEnter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  void saveName()
}
async function saveName() {
  const now = naming.value
  if (!now || !writable.value) return
  const name = now.name.trim(), before = list.value.groups.find((group) => group.groupId === now.groupId)?.name
  if (!name || name === before) { naming.value = null; return }
  if (await write(() => flowTestCaseGroupRename(props.flowId, now.groupId, name)) && naming.value === now) naming.value = null
}
async function deleteGroup(groupId: string) {
  if (writable.value) await write(() => flowTestCaseGroupRemove(props.flowId, groupId))
}
const keysOf = (cases: readonly FlowTestCaseRow[]) => cases.map((row) => row.key)
/** A new group with these cases in it; its name can be written at once. `stay`: the shown group is not left for it. */
async function addGroup(cases: readonly FlowTestCaseRow[], stay = false) {
  menu.value = null
  if (!writable.value) return
  let made: FlowTestCaseGroup | null = null
  const ok = await write(async () => {
    made = await flowTestCaseGroupAdd(props.flowId, freeGroupName(t(k('new_group')), list.value.groups.map((group) => group.name)))
    if (cases.length) await flowTestCaseAssign(props.flowId, keysOf(cases), made.groupId)
  })
  const group = made as FlowTestCaseGroup | null
  if (!group || !list.value.groups.some((known) => known.groupId === group.groupId)) return
  if (!stay) { view.value = groupView(group.groupId); if (ok && cases.length) picks.value = [] }
  await startNaming(group)
}
async function moveCase(row: FlowTestCaseRow, groupId: string | null) {
  menu.value = null
  if (writable.value && row.groupId !== groupId) await write(() => flowTestCaseAssign(props.flowId, [row.key], groupId))
}
async function movePicks(groupId: string | null) {
  const cases = picked.value
  menu.value = null
  if (!writable.value || !cases.length) return
  if (!await write(() => flowTestCaseAssign(props.flowId, keysOf(cases), groupId))) return
  view.value = viewAfterRead(groupView(groupId), list.value)
  picks.value = []
}

/** The edit window is saving or deleting its case. What would close or replace that window is off until it is done. */
const saving = ref(false)
function onBusy(value: boolean) { saving.value = value; emit('busy', value) }

// ── Put in the card: it closes this window, so it and a save of the edit window never run at the same time. ──
const putting = ref(false)
/** The card has ended: the scenario window or any case of the card says so. */
const ended = computed(() => !!props.card && (props.card.ended()
  || list.value.cases.some((row) => row.cards.some((user) => user.nodeKey === props.card?.nodeKey && user.ended))))
const puttable = computed(() => writable.value && !saving.value && !!props.card && picked.value.length > 0 && !ended.value && props.card.addable())
async function put() {
  const card = props.card, keys = keysOf(picked.value)
  if (!card || !puttable.value || putting.value) return
  putting.value = true
  const ok = await write(() => flowTestCasePut(props.flowId, card.nodeKey, keys), true)
  putting.value = false
  if (!ok) return
  emit('close')
  await reloadFlowScenarios(props.flowId)
}

// ── The edit window of one case ──
let edits = 0
const editedRow = computed(() => caseIn(list.value.cases, editing.value?.known ?? null))
const editedGroupName = computed(() => {
  const groupId = editing.value?.known ? editedRow.value?.groupId ?? null : editing.value?.groupId ?? null
  return list.value.groups.find((group) => group.groupId === groupId)?.name ?? ''
})
function editCase(row: FlowTestCaseRow) {
  menu.value = null
  editing.value = { id: ++edits, known: { key: row.key, title: row.title }, groupId: row.groupId }
}
function addCase() {
  menu.value = null
  if (writable.value) editing.value = { id: ++edits, known: null, groupId: viewGroup(view.value) }
}
/** The list is read again, and the scenario windows of the Flow when a case changed. */
async function onWritten(before: RememberedCase | null, after: RememberedCase | null) {
  if (before && after) picks.value = picks.value.map((known) => (known.key === before.key ? after : known))
  await Promise.all([load(), before && after ? reloadFlowScenarios(props.flowId) : null])
}
</script>
<style scoped>
.heading { display: inline-flex; align-items: center; gap: 8px; min-width: 0; } .heading small { color: var(--fg2-muted); font-size: 12px; font-weight: 400; }
.window-actions { display: flex; align-items: center; gap: 6px; }
/* The window's body has a margin of its own: the two panes and the bar go up to the window's edges. */
.cases { display: flex; flex-direction: column; height: calc(100% + 24px); min-height: 0; margin: -12px -14px; color: var(--fg2-text); font-size: 12px; }
.state { margin: 12px 14px; }
.panes { display: grid; flex: 1; grid-template-columns: 220px minmax(0, 1fr); min-height: 0; }
.groups { overflow: auto; padding: 10px 8px; border-right: 1px solid var(--fg2-line); scrollbar-width: thin; }
.group { display: flex; justify-content: space-between; gap: 8px; width: 100%; padding: 8px 11px; border: 0; border-radius: 6px; background: none; color: inherit; font: inherit; font-size: 13px; text-align: left; cursor: pointer; }
.group b { overflow: hidden; font-weight: inherit; text-overflow: ellipsis; white-space: nowrap; } .group span { flex: none; color: var(--fg2-muted); }
.group:hover { background: var(--fg2-hover, #12283d); } .group.on { background: var(--fg2-selected, #1b3a5a); font-weight: 700; }
.group-line { display: flex; align-items: center; gap: 4px; } .group-line .group { flex: 1; min-width: 0; } .group-line .icon { width: 28px; min-width: 28px; padding: 0; }
.group-line.editing { padding: 3px 0; }
.group-name { flex: 1; min-width: 0; height: 28px; box-sizing: border-box; padding: 0 8px; border: 1px solid var(--fg2-accent, #6eb4ff); border-radius: 6px; background: var(--fg2-field, #0a1624); color: inherit; font: inherit; font-size: 13px; }
.list { min-width: 0; overflow: auto; padding: 12px 14px; scrollbar-width: thin; }
table { width: 100%; border-collapse: collapse; }
th, td { height: 37px; box-sizing: border-box; padding: 0 8px; border-bottom: 1px solid var(--fg2-line); } th { color: var(--fg2-muted); font-weight: 400; text-align: left; white-space: nowrap; }
.wide { width: 100%; }
.title { max-width: 0; font-weight: 600; } .title div { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.picked td { background: rgba(59, 130, 246, 0.15); }
.box { display: grid; place-items: center; width: 15px; height: 15px; box-sizing: border-box; padding: 0; border: 1.5px solid var(--fg2-muted); border-radius: 4px; background: none; cursor: pointer; }
.box.on { border-color: #2563eb; background: #2563eb; }
.box.on::after { width: 8px; height: 4px; box-sizing: border-box; border: solid #fff; border-width: 0 0 2px 2px; content: ''; transform: translateY(-1px) rotate(-45deg); }
.box:disabled { opacity: 0.4; cursor: default; }
.row-buttons { display: flex; justify-content: flex-end; gap: 5px; }
.icon { display: inline-flex; align-items: center; justify-content: center; gap: 4px; min-width: 30px; height: 26px; box-sizing: border-box; padding: 0 7px; border: 1px solid var(--fg2-line-strong); border-radius: 6px; background: var(--fg2-control-surface-flat); color: var(--fg2-control-fg); font: inherit; font-weight: 650; cursor: pointer; }
.icon.cards { min-width: 50px; } .icon:hover:not(:disabled), .icon.on { border-color: var(--fg2-accent, #6eb4ff); background: var(--fg2-selected, #1c3f63); color: var(--fg2-text); }
.icon:disabled { opacity: 0.35; cursor: default; } .icon.danger { color: #ff9eae; }
.anchor { position: relative; } .anchor.first { margin-right: auto; }
.menu { position: absolute; z-index: 8; width: 130px; max-height: 172px; overflow: auto; box-sizing: border-box; padding: 5px; border: 1px solid var(--fg2-line-strong); border-radius: 8px; background: var(--fg2-panel); box-shadow: 0 8px 24px rgba(0, 0, 0, 0.6); scrollbar-width: thin; }
.menu.right { top: 30px; right: 0; } .menu.right.up { top: auto; bottom: 30px; } .menu.left { bottom: 36px; left: 0; width: 170px; }
/* The card numbers: five on a line, the rest scrolls inside the box (its scroll bar has room of its own). */
.menu.numbers { display: grid; grid-template-columns: repeat(var(--columns), 45px); gap: 5px; width: max-content; padding: 6px; } .menu.numbers.many { overflow-y: scroll; }
.numbers button { width: 45px; box-sizing: border-box; padding: 5px 0; border: 1px solid var(--fg2-line-strong); border-radius: 5px; background: none; color: inherit; font: inherit; font-weight: 650; text-align: center; cursor: pointer; }
.numbers button:disabled { opacity: 0.35; cursor: default; } .numbers button:hover:not(:disabled) { background: var(--fg2-selected, #1f4264); }
.refusal { flex: none; margin: 0; padding: 6px 14px; }
.bar { display: flex; flex: none; align-items: center; justify-content: flex-end; gap: 8px; padding: 10px 14px; border-top: 1px solid var(--fg2-line); }
button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: 1px; }
@media (max-width: 640px) { .panes { grid-template-columns: 130px minmax(0, 1fr); } }
</style>
