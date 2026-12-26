<template>
  <div ref="scroller" class="phone" data-test="station-phone" @scroll="readOn">
    <div class="phone-bar">
      <button v-if="inside" type="button" class="phone-act" data-test="phone-back" @click="back"><GitIcon name="back" :size="16" />{{ word(trail.length ? 'back' : 'branches') }}</button>
      <template v-else>
        <span v-if="remote === false" class="phone-none" data-test="station-no-remote"><GitIcon name="cloud" :size="16" />{{ word('no_remote') }}</span>
        <button v-for="{ op, name, title, count, blocked } in sync" :key="op" type="button" class="phone-act is-sync" :class="{ 'is-go': count && !blocked }" :disabled="busy || blocked" :title="title" :data-test="`station-${op}`" @click="emit('sync', op, $event.currentTarget as HTMLElement)"><GitIcon :name="OP_ICONS[op]" :size="16" /><span class="phone-act-name">{{ name }}</span> {{ word(op) }}<b v-if="count">{{ count }}</b></button>
        <button type="button" class="phone-act is-icon" :disabled="refreshing" :title="word('refresh')" :aria-label="word('refresh')" data-test="phone-refresh" @click="emit('refresh')"><GitIcon name="refresh" :size="18" /></button>
      </template>
    </div>
    <p v-if="historyError" class="phone-note is-error" role="alert">{{ historyError }} <button type="button" class="phone-act is-icon" :title="word('refresh')" :aria-label="word('refresh')" data-test="phone-retry" @click="emit('retry')"><GitIcon name="refresh" :size="18" /></button></p>
    <div v-show="!inside" data-test="phone-list">
      <div v-for="merge in stopped" :key="merge.mergeId" class="phone-band" role="status" data-test="station-band">
        <GitIcon name="conflict" :size="18" />
        <span class="phone-band-text"><b>{{ merge.conflicts ? t('gui.git.station.conflicts', { n: merge.conflicts }) : word('conflicts_unknown') }}</b><span>{{ merge.source }} → {{ merge.target }}</span></span>
        <button v-if="canAbort" type="button" class="phone-act" :disabled="busy" data-test="station-abort" @click="emit('abort', merge, $event.currentTarget as HTMLElement)"><GitIcon name="x" :size="16" />{{ word('abort') }}</button>
      </div>
      <GitStationBranches class="is-phone" :branches="branches" :merges="merges" :history="history" :pick="null" :loading="loading" :error="listError" :can-create="canCreate" :busy="busy" @choose="emit('choose', $event)" @create="emit('create', $event)" />
    </div>
    <div v-if="inside" class="phone-page" data-test="phone-page">
      <GitStationDetail class="is-phone" :pick="pick" :history="history" :branches="branches" :merges="merges" :busy="busy" :actions-of="actionsOf" @pick="emit('pick', $event)" @pick-act="(...sent) => emit('pickAct', ...sent)" @pick-menu="(...sent) => emit('pickMenu', ...sent)" @copied="emit('copied', $event)" />
      <template v-if="line.length">
        <h4>{{ word('commit_list') }}</h4>
        <div class="phone-commits" data-test="phone-commits">
          <button v-for="commit in line" :key="commit.sha" type="button" :title="commit.title" :data-commit="commit.sha" @click="emit('pick', commit.pick)"><span>{{ commit.title }}</span><time :datetime="commit.at">{{ commit.time }}</time></button>
        </div>
        <p v-if="loadingMore" class="phone-note" role="status">{{ word('loading') }}</p>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
// The Git station on a phone: the branch list, and a page for each pick in place of the graph. The base's page has the
// commits of its own line, which is where the merged Flows are found here.
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import GitIcon from './GitIcon.vue'
import GitStationBranches from './GitStationBranches.vue'
import GitStationDetail from './GitStationDetail.vue'
import { OP_ICONS, type BranchOp, type BranchRow, type MenuPlace, type PickAction, type StationOp } from './stationBranches'
import { baseLine, commitTitle, shortTime, type StationPick } from './stationGraph'
import type { StationBranch, StationCommit, StationHistory, StationMerge } from './stationWire'

const props = defineProps<{
  pick: StationPick | null
  history: StationHistory | null
  branches: readonly StationBranch[]
  merges: readonly StationMerge[]
  /** The merges a conflict holds. */
  stopped: readonly StationMerge[]
  /** Fetch and push of the project's base, by its name, each with what is waiting for it. */
  sync: readonly { op: BranchOp; name: string; title: string; count: number; blocked: boolean }[]
  /** The project has an origin; null while that is not known. */
  remote: boolean | null
  loading: boolean
  listError: string
  historyError: string
  /** Everything is being read again. */
  refreshing: boolean
  loadingMore: boolean
  canCreate: boolean
  canAbort: boolean
  /** An action of this project is running. */
  busy: boolean
  actionsOf: (pick: StationPick) => PickAction[]
}>()
const emit = defineEmits<{
  choose: [row: BranchRow]
  create: [button: HTMLElement]
  sync: [op: BranchOp, button: HTMLElement]
  abort: [merge: StationMerge, button: HTMLElement]
  refresh: []
  more: []
  retry: []
  pick: [pick: StationPick]
  pickAct: [op: StationOp, pick: StationPick, button: HTMLElement]
  pickMenu: [pick: StationPick, at: MenuPlace]
  copied: [sha: string]
  /** One page back, to this pick; without one, to the list. */
  back: [pick?: StationPick]
}>()

const { t } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

// ── The pages ──
const scroller = ref<HTMLElement | null>(null)
/** The page of the pick is shown, not the list. */
const inside = ref(false)
/** The pages below the shown one, each with the place it was left at. */
const trail = shallowRef<{ pick: StationPick; top: number }[]>([])
let listTop = 0
const keyOf = (pick: StationPick): string => (pick.kind === 'branch' ? `${pick.remote} ${pick.name}` : `${pick.kind === 'flow' ? pick.groupId : ''} ${pick.sha ?? ''}`)
async function goTo(top: number): Promise<void> {
  await nextTick()
  if (scroller.value) scroller.value.scrollTop = top
}
/** Open the page of a pick. The window calls it before the pick changes. */
function enter(next: StationPick): void {
  const top = scroller.value?.scrollTop ?? 0
  if (!inside.value) listTop = top
  else if (!props.pick || keyOf(props.pick) === keyOf(next)) return
  else trail.value = [...trail.value, { pick: props.pick, top }]
  inside.value = true
  void goTo(0)
}
/** Back to the list, where it was left. */
function leave(): void {
  if (!inside.value) return
  inside.value = false
  trail.value = []
  void goTo(listTop)
}
function back(): void {
  const last = trail.value[trail.value.length - 1]
  if (last) {
    trail.value = trail.value.slice(0, -1)
    void goTo(last.top)
  } else leave()
  emit('back', last?.pick)
}
/** A branch that is gone has no page to go back to. */
watch(() => props.branches, (rows) => {
  trail.value = trail.value.filter(({ pick }) => pick.kind !== 'branch' || rows.some((row) => row.name === pick.name && (row.kind === 'remote_only') === pick.remote))
})
defineExpose({ enter, leave })

// ── The commits of the base's line ──
/** The next page is asked for this many px before the end. */
const AHEAD = 400
const merged = (name: string): string => t('gui.git.station.merged_branch', { name })
function pickOf({ sha, kind, groupId }: StationCommit, { flows }: StationHistory): StationPick {
  return kind === 'flow_merge' && groupId && flows.some((flow) => flow.groupId === groupId) ? { kind: 'flow', groupId, sha } : { kind: 'commit', sha }
}
const line = computed(() => {
  const { pick, history } = props
  if (!inside.value || !history || pick?.kind !== 'branch' || pick.remote || pick.name !== history.base.branch) return []
  return baseLine(history).map((commit) => ({
    sha: commit.sha, title: commitTitle(history, commit, merged), at: commit.committedAt ?? undefined, time: shortTime(commit.committedAt), pick: pickOf(commit, history),
  }))
})
function readOn(): void {
  const { value: view } = scroller
  if (!view || !line.value.length || !props.history?.nextCursor || props.loadingMore || props.refreshing || props.historyError) return
  if (view.scrollTop + view.clientHeight >= view.scrollHeight - AHEAD) emit('more')
}
// A page of the history may add too few of these commits to fill the screen.
watch([line, () => props.loadingMore, () => props.refreshing, () => props.historyError], readOn, { flush: 'post' })
</script>

<style scoped>
.phone { box-sizing: border-box; height: 100%; padding-bottom: 20px; border: 1px solid var(--fg2-line); border-radius: var(--fg2-control-radius); background: var(--fg2-inset-bg); overflow: hidden auto; }
.phone-bar { position: sticky; top: 0; z-index: 1; display: flex; align-items: center; gap: 6px; padding: 8px 10px; border-bottom: 1px solid var(--fg2-line); background: linear-gradient(var(--fg2-inset-bg), var(--fg2-inset-bg)), var(--fg2-panel); }
.phone-act { display: inline-flex; flex: none; align-items: center; justify-content: center; gap: 6px; height: 40px; padding: 0 13px 0 10px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius); background: none; color: var(--fg2-text-2); font: inherit; font-weight: 650; white-space: nowrap; cursor: pointer; }
.phone-act b { box-sizing: border-box; min-width: 18px; padding: 1px 5px; border-radius: 9px; background: color-mix(in srgb, var(--fg2-bg) 40%, transparent); text-align: center; }
.phone-act.is-go { border-color: var(--fg2-blue); background: color-mix(in srgb, var(--fg2-blue) 72%, var(--fg2-bg)); color: var(--fg2-on-blue, var(--fg2-text)); }
.phone-act.is-go b { color: var(--fg2-text); }
.phone-act.is-icon { width: 40px; padding: 0; border-color: transparent; }
.phone-bar .phone-act.is-icon { margin-left: auto; }
/* Both buttons with their numbers and the refresh beside them are one line of 360px; only a long name of the branch is cut. */
.phone-act.is-sync { flex: 0 1 auto; gap: 4px; min-width: 0; padding: 0 9px 0 7px; }
.phone-act.is-sync > * { flex: none; }
.phone-act.is-sync > .phone-act-name { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.phone-act:disabled { opacity: var(--fg2-control-disabled-opacity-strong); cursor: default; }
.phone-act:focus-visible, .phone-commits button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: -2px; }
.phone-none { display: inline-flex; align-items: center; gap: 6px; color: var(--fg2-muted); }
.phone-note { margin: 0; padding: 10px; color: var(--fg2-muted); }
.phone-note.is-error { color: var(--fg2-status-danger-fg); }
.phone-band { display: flex; align-items: center; gap: 10px; min-height: 44px; padding: 8px 10px; border-bottom: 1px solid var(--fg2-status-danger-border); background: var(--fg2-status-danger-bg); color: var(--fg2-status-danger-fg); }
.phone-band-text { flex: 1; min-width: 0; }
.phone-band-text > * { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.phone-band-text > span { color: var(--fg2-text-2); font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; font-size: var(--fg2-theme-fs-sub, 12.5px); }
.phone-band .phone-act { height: 36px; }
.phone-page { display: flex; flex-direction: column; gap: 12px; padding: 14px 14px 20px; }
.phone-page h4 { margin: 6px 0 0; color: var(--fg2-text); font-size: var(--fg2-theme-fs-body, 14.5px); }
.phone-commits { border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-theme-r, 9px); overflow: hidden; }
.phone-commits button { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 44px; padding: 10px 12px; border: 0; border-top: 1px solid var(--fg2-line); background: none; color: var(--fg2-text-2); font: inherit; font-size: var(--fg2-theme-fs-body, 14px); text-align: left; cursor: pointer; }
.phone-commits button:first-child { border-top: 0; }
.phone-commits button:hover { background: var(--fg2-splitter-hover-bg); }
.phone-commits span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.phone-commits time { flex: none; color: var(--fg2-muted); font-size: 12px; font-variant-numeric: tabular-nums; }
/* A phone's screen has no edge to spare. */
@media (max-width: 600px) {
  .phone { border: 0; border-radius: 0; }
}
</style>
