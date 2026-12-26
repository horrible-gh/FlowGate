<template>
  <section class="detail" :aria-label="word('picked')" data-test="station-detail">
    <template v-if="view">
      <div class="detail-top">
        <span v-if="view.group" class="detail-kind" :data-group="view.group"><GitIcon :name="GROUP_ICONS[view.group]" :size="13" />{{ word(`group.${view.group}`) }}</span>
        <h3 :class="{ 'detail-code': view.code }">{{ view.title }}</h3>
      </div>
      <div v-if="buttons.length || hasMore" class="detail-actions">
        <template v-for="{ op, blocked, count } in buttons" :key="op">
          <CopyButton v-if="op === 'copy'" v-slot="{ state }" :text="commit?.sha ?? ''" :label="word('copy')" :done-label="word('copy')" :failed-label="word('copy_failed')" :data-op="op" @copied="(done) => done && commit && emit('copied', commit.sha.slice(0, 7))"><GitIcon :name="OP_ICONS[op]" /><span aria-live="polite">{{ word(state === 'failed' ? 'copy_failed' : 'copy') }}</span></CopyButton>
          <Button v-else :variant="isMain(op) ? 'primary' : 'secondary'" :disabled="(busy && op !== 'open_flow') || blocked !== null" :title="blockedText({ blocked, count }, t, te) || undefined" :data-op="op" @click="press(op, $event)"><GitIcon :name="OP_ICONS[op]" />{{ labelOf(op) }}</Button>
        </template>
        <Button v-if="hasMore" class="detail-more" :disabled="busy" aria-haspopup="menu" :title="word('more')" :aria-label="word('more')" data-test="detail-more" @click="openMenu"><GitIcon name="more" /></Button>
      </div>
      <dl v-if="view.state || view.rows.length">
        <div v-if="view.state" data-row="status">
          <dt>{{ word('status') }}</dt>
          <dd class="detail-state" :style="{ color: STATE_COLORS[view.state] }"><GitIcon :name="view.state" />{{ word(`state.${view.state}`) }}</dd>
        </div>
        <div v-for="{ label, value, code } in view.rows" :key="label" :data-row="label">
          <dt>{{ word(label) }}</dt>
          <dd :class="{ 'detail-code': code }" :title="code ? value : undefined">{{ value }}</dd>
        </div>
      </dl>
      <p v-if="view.fetchFirst" class="detail-note" data-test="fetch-first">{{ word('fetch_first') }}</p>
      <template v-if="view.commits?.length">
        <h4>{{ word('commit_list') }} <span>{{ view.commits.length }}</span></h4>
        <div class="detail-commits" data-test="detail-commits">
          <button v-for="{ sha, subject } in view.commits" :key="sha" type="button" :title="subject" :data-commit="sha" @click="emit('pick', { kind: 'commit', sha })">{{ subject }}</button>
        </div>
      </template>
    </template>
  </section>
</template>

<script setup lang="ts">
// The Git station's right column: the commit, Flow or branch picked on the graph or in the branch list.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../components/ui/Button.vue'
import CopyButton from '../../components/ui/CopyButton.vue'
import GitIcon from './GitIcon.vue'
import { GROUP_ICONS } from './GitStationBranches.vue'
import { blockedText, distanceOf, groupOf, isMerging, OP_ICONS, type BranchGroup, type Distance, type MenuPlace, type PickAction, type StationOp } from './stationBranches'
import { flowNumber, flowTitle, pickedSha, reached, shortTime, STATE_COLORS, type StationPick } from './stationGraph'
import type { StationBranch, StationCommit, StationFlow, StationFlowState, StationHistory, StationMerge } from './stationWire'

interface Row {
  /** A key of the station's texts. */
  label: string
  value: string
  code?: boolean
}
interface View {
  group: BranchGroup | null
  title: string
  code: boolean
  state: StationFlowState | null
  rows: Row[]
  /** The project's base and origin's both have commits the other lacks. */
  fetchFirst?: boolean
  /** null while the pages read so far cannot tell. */
  commits: StationCommit[] | null
}

const props = withDefaults(defineProps<{
  pick: StationPick | null
  history: StationHistory | null
  branches: readonly StationBranch[]
  merges: readonly StationMerge[]
  /** An action of this project is running. */
  busy: boolean
  /** What may be done with the pick. */
  actionsOf?: (pick: StationPick) => PickAction[]
}>(), { actionsOf: () => [] })
const emit = defineEmits<{
  pickAct: [op: StationOp, pick: StationPick, button: HTMLElement]
  pickMenu: [pick: StationPick, at: MenuPlace]
  /** A commit of the list was pressed. */
  pick: [pick: StationPick]
  /** The commit's number was put on the clipboard; this is the number as it is shown. */
  copied: [sha: string]
}>()

const { t, te } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

const byId = computed(() => new Map((props.history?.commits ?? []).map((item) => [item.sha, item])))
const flowAt = (groupId: string | null): StationFlow | null => props.history?.flows.find((item) => item.groupId === groupId) ?? null
const commit = computed(() => (props.pick?.kind === 'commit' ? byId.value.get(props.pick.sha) ?? null : null))
/** The Flow the picked commit belongs to. */
const owner = computed(() => (commit.value?.groupId ? flowAt(commit.value.groupId) : null))

/** The commits `tips` reach and `into` does not, without the inner merges; null while the pages read so far cannot tell. */
function commitsBeyond(tips: readonly string[], into: string | null | undefined): StationCommit[] | null {
  if (!into || !byId.value.has(into)) return null
  const had = reached(byId.value, into)
  for (const sha of [...had]) for (const parent of byId.value.get(sha)!.parents) had.add(parent)
  const found = new Set<string>()
  const open = [...tips]
  while (open.length) {
    const sha = open.pop()!
    if (had.has(sha) || found.has(sha)) continue
    const item = byId.value.get(sha)
    if (!item) return null
    found.add(sha)
    open.push(...item.parents)
  }
  return [...byId.value.values()].filter(({ sha, kind }) => found.has(sha) && (kind === 'commit' || kind === 'branch_merge'))
}
const broughtBy = (merge: StationCommit): StationCommit[] | null => commitsBeyond(merge.parents.slice(1), merge.parents[0])

/** One row with the numbers above zero; none when both are zero or not measured. */
function countRow(label: string, counts: Distance | null): Row[] {
  const value = [counts?.ahead && `↑ ${counts.ahead}`, counts?.behind && `↓ ${counts.behind}`].filter(Boolean).join(' \u00a0 ')
  return value ? [{ label, value }] : []
}
function timeRow(label: string, sha: string | null): Row[] {
  const value = shortTime((sha && byId.value.get(sha)?.committedAt) || null)
  return value ? [{ label, value }] : []
}

function branchView(name: string, remote: boolean): View {
  const { history } = props
  const row = props.branches.find((item) => item.name === name && (item.kind === 'remote_only') === remote) ?? null
  const isBase = !remote && (history ? history.base.branch === name : row?.kind === 'base')
  const tip = history && pickedSha(history, { kind: 'branch', name, remote })
  const distance = distanceOf(history, name, remote)
  const counts = distance ? countRow(`against_${distance.against}`, distance) : []
  const project = !remote && history?.projectBase.branch === name ? history.projectBase : null
  const onRemote = remote || (row?.hasRemote ?? !!history?.refs.some((ref) => ref.kind === 'remote' && ref.name === name))
  return {
    group: row ? groupOf(row, history?.base.branch) : remote ? 'remote' : isBase ? 'base' : 'local',
    title: name,
    code: true,
    state: !remote && isMerging(props.merges, name) ? 'merging' : null,
    rows: [
      ...counts,
      ...(counts.length && distance?.against === 'remote' ? [] : [{ label: 'on_remote', value: word(onRemote ? 'present' : 'absent') }]),
      ...timeRow('last_commit', tip),
    ],
    fetchFirst: !!project?.ahead && !!project.behind,
    commits: isBase || !tip ? null : commitsBeyond([tip], history?.base.tip),
  }
}

/** The branch a merge went into, as its title has it; one into `main` has no such part. */
const mergedInto = (merge: StationCommit | undefined): string | undefined => / into '(.+?)'/.exec(merge?.subject ?? '')?.[1]

function flowView(flow: StationFlow, history: StationHistory, sha: string | undefined): View {
  const shown = { group: 'managed' as const, title: flowTitle(flow), code: false }
  const merge = sha ? byId.value.get(sha) : undefined
  if (sha && (!merge || merge.kind === 'flow_merge')) {
    return {
      ...shown,
      state: 'merged',
      rows: [{ label: 'merged_into', value: mergedInto(merge) ?? flow.workBase ?? history.base.branch, code: true }, ...timeRow('merged_at', sha)],
      commits: merge ? broughtBy(merge) : null,
    }
  }
  const tip = pickedSha(history, { kind: 'flow', groupId: flow.groupId })
  const parent = history.refs.find((ref) => ref.kind !== 'remote' && ref.name === flow.workBase)?.tip
  // Nothing is left to do on a merged Flow, unless its state needs a look.
  const done = flow.merged && (flow.state === null || flow.state === 'waiting' || flow.state === 'working')
  return {
    ...shown,
    state: done ? 'merged' : flow.state,
    rows: [
      ...(flow.workBase ? [{ label: 'parent_branch', value: flow.workBase, code: true }] : []),
      ...(flow.merged || !flow.branch ? [] : countRow('beyond_parent', distanceOf(history, flow.branch))),
    ],
    commits: tip ? commitsBeyond([tip], parent) : null,
  }
}

const view = computed((): View | null => {
  const { pick, history } = props
  if (pick?.kind === 'branch') return branchView(pick.name, pick.remote)
  if (pick?.kind === 'flow') {
    const flow = flowAt(pick.groupId)
    return flow && history && flowView(flow, history, pick.sha)
  }
  const { value } = commit
  return value && {
    group: null,
    title: value.subject,
    code: false,
    state: null,
    rows: [{ label: 'commit', value: value.sha.slice(0, 7), code: true }, ...timeRow('when', value.sha)],
    commits: value.parents.length > 1 ? broughtBy(value) : null,
  }
})

/** The actions with a button of their own; a branch has the others in its menu. */
const BUTTONS: Record<StationPick['kind'], readonly StationOp[]> = { branch: ['merge', 'create', 'import'], flow: ['open_flow'], commit: ['copy', 'open_flow'] }
const actions = computed(() => (props.pick ? props.actionsOf(props.pick) : []))
const buttons = computed(() => {
  const kind = props.pick?.kind
  if (!kind) return []
  return BUTTONS[kind].flatMap((op) => actions.value.filter((action) => action.op === op && (kind !== 'commit' || op !== 'open_flow' || !!owner.value)))
})
const hasMore = computed(() => props.pick?.kind === 'branch' && !props.pick.remote && actions.value.length > 0)
const isMain = (op: StationOp): boolean => op === 'merge' || op === 'import' || (op === 'open_flow' && props.pick?.kind === 'flow')
const labelOf = (op: StationOp): string => (op === 'open_flow' && owner.value ? t('gui.git.station.open_named', { name: flowNumber(owner.value) || flowTitle(owner.value) }) : word(op))
function press(op: StationOp, event: MouseEvent): void {
  if (props.pick) emit('pickAct', op, props.pick, event.currentTarget as HTMLElement)
}
function openMenu(event: MouseEvent): void {
  if (props.pick) emit('pickMenu', props.pick, event.currentTarget as HTMLElement)
}
</script>

<style scoped>
.detail { display: flex; flex-direction: column; gap: 12px; min-width: 0; padding: 16px; overflow: auto; font-size: 13px; }
.detail-top { display: flex; flex-direction: column; gap: 7px; }
.detail-code { font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; }
.detail h3 { margin: 0; color: var(--fg2-text); font-size: 16px; letter-spacing: -0.3px; overflow-wrap: anywhere; }
.detail h3.detail-code { font-size: var(--fg2-theme-fs-title, 14.5px); }
.detail-kind { --kind: var(--fg2-text-2); display: inline-flex; align-self: flex-start; align-items: center; gap: 5px; height: 23px; padding: 0 9px 0 7px; border-radius: var(--fg2-theme-r, 6px); background: color-mix(in srgb, var(--kind) 18%, transparent); color: var(--kind); font-size: 12px; font-weight: 700; }
.detail-kind[data-group='base'] { --kind: var(--fg2-blue); }
.detail-kind[data-group='local'] { --kind: var(--fg2-status-success-fg); }
.detail-kind[data-group='managed'] { --kind: var(--fg2-purple); }
.detail-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.detail-actions button { height: 34px; padding: 0 12px 0 9px; font-size: 13px; }
.detail-actions button :deep(.ui-btn-content) { gap: 6px; }
.detail-actions button.detail-more { width: 34px; padding: 0; }
.detail dl { display: grid; gap: 12px; margin: 0; }
.detail dl > div { display: flex; justify-content: space-between; gap: 12px; }
.detail dt { flex: none; color: var(--fg2-muted); }
.detail dd { min-width: 0; margin: 0; overflow: hidden; color: var(--fg2-text); font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.detail dd.detail-state { display: inline-flex; align-items: center; gap: 5px; }
.detail .detail-note { margin: -4px 0 0; color: var(--fg2-status-warning-fg); font-size: 12px; }
.detail h4 { margin: 6px 0 0; color: var(--fg2-text); font-size: var(--fg2-theme-fs-body, 14.5px); }
.detail h4 span { color: var(--fg2-muted); font-weight: 500; }
.detail-commits { flex: none; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-theme-r, 9px); overflow: hidden; }
.detail-commits button { display: block; width: 100%; padding: 7px 10px; border: 0; border-top: 1px solid var(--fg2-line); background: none; color: var(--fg2-text-2); font: inherit; font-size: var(--fg2-theme-fs-sub, 12.5px); text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; cursor: pointer; }
.detail-commits button:first-child { border-top: 0; }
.detail-commits button:hover { background: var(--fg2-splitter-hover-bg); }
.detail-commits button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: -2px; }
html[data-device]:not([data-device='desktop']) .detail-actions button { position: relative; }
html[data-device]:not([data-device='desktop']) .detail-actions button::after { content: ''; position: absolute; inset: -5px 0; }
/* A phone's: the page around it has the room and scrolls. */
.detail.is-phone { padding: 0; overflow: visible; font-size: var(--fg2-theme-fs-body, 14.5px); }
.detail.is-phone h3 { font-size: var(--fg2-theme-fs-title, 18px); }
.detail.is-phone .detail-actions button { height: 40px; padding: 0 13px 0 10px; font-size: var(--fg2-theme-fs-body, 14.5px); }
.detail.is-phone .detail-actions button.detail-more { width: 40px; padding: 0; }
.detail.is-phone .detail-commits button { min-height: 44px; padding: 10px 12px; font-size: var(--fg2-theme-fs-body, 14px); }
</style>
