<template>
  <div class="mpane" data-test="mobile-git-pane">
    <MobileHeader :title="t('title')" />
    <div class="mgit-body">
      <button ref="opener" type="button" class="mgit-station" data-test="mobile-git-station" @click="openStation">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="KIND_ICONS.git" /></svg>
        <span class="mgit-station-text"><b>{{ g('title') }}</b><small v-if="projectName">{{ projectName }}</small></span>
        <span class="mgit-station-next" aria-hidden="true">›</span>
      </button>
      <DesignerGitPanel v-if="flow" :project-id="flow.projectId" :flow="flowRef" :active="active" :refresh-token="changes" @station="openStation" />
      <p v-else class="mpane-note" data-test="mobile-git-no-flow">{{ t('no_flow') }}</p>
    </div>
    <!-- Over the whole screen, the tab bar too. -->
    <section v-if="stationOpen && projectId" ref="screen" class="mgit-screen" role="dialog" aria-modal="true" tabindex="-1" :aria-label="g('title')" data-test="mobile-git-station-screen" @keydown.esc.stop="closeStation">
      <MobileHeader :title="g('title')" :back-label="g('back')" @back="closeStation" />
      <GitStation class="mgit-screen-body" :project-id="projectId" :read-only="false" :changed="onChanged" @open-flow="showFlow" />
    </section>
  </div>
</template>

<script setup lang="ts">
// The Git tab: the Git station, which needs a project only, and under it the Designer's Git panel on the open Flow.
// `active`: the tab is shown.
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { KIND_ICONS } from '@/core/overlay/modelessRegistry'
import { DesignerGitPanel, GitStation } from '@/features/git'
import { useProjectStore } from '@/features/project'
import { buildExplorerProject, projectNodeId } from '@/features/project/explorer/projectExplorerTree'
import MobileHeader from '../MobileHeader.vue'
import { useMobileContext } from '../mobileContext'
import { useMobileMessages } from '../mobileMessages'

defineProps<{ active: boolean }>()

const ctx = useMobileContext()
const { state, flowRef } = ctx
const flow = computed(() => state.flow)
const projectStore = useProjectStore()
const { t: gt } = useI18n({ useScope: 'global' })
const g = (key: string): string => gt(`gui.git.station.${key}`)

const projectId = computed(() => state.flow?.projectId ?? projectStore.currentProjectId)
const projectName = computed(() => (projectId.value ? projectStore.projectNameOf(projectId.value) || projectId.value : ''))
const stationOpen = ref(false)
const opener = ref<HTMLElement | null>(null)
const screen = ref<HTMLElement | null>(null)
/** Times the station has changed the repository: the panel reads again. */
const changes = ref(0)
function onChanged(): void { changes.value += 1 }
function openStation(): void {
  if (!projectId.value) { ctx.showHome('projects'); return }
  stationOpen.value = true
  void nextTick(() => screen.value?.focus({ preventScroll: true }))
}
function closeStation(): void {
  stationOpen.value = false
  void nextTick(() => opener.value?.focus({ preventScroll: true }))
}
watch(projectId, () => { stationOpen.value = false })

/** The chat of the Flow. Its Group is in the project's tree, where finished and archived Flows are read too. */
async function showFlow({ flowId, flowName }: { flowId: string; flowName: string }): Promise<void> {
  const pid = projectId.value
  if (!pid) return
  try {
    const nodes = await projectStore.fetchGroupTree(pid, { includeTerminal: true, includeArchived: true })
    const group = buildExplorerProject(nodes, projectNodeId(pid), pid)?.groups.find((item) => item.flows.some((row) => row.id === flowId))
    if (!group || !stationOpen.value || projectId.value !== pid) return
    stationOpen.value = false
    projectStore.recordRecentFlow({ id: flowId, name: flowName, projectId: pid, groupId: group.id })
    ctx.openFlow({ projectId: pid, moduleId: group.id, flowId, flowName })
  } catch { /* The station stays open. */ }
}

const t = useMobileMessages('git', {
  ko: { title: 'Git', no_flow: '플로우를 먼저 고르세요.', view_content: '내용 보기', card_handled_mobile: '이 충돌은 PC 화면에서 그 카드의 ‘병합 · 충돌’ 탭에서 처리합니다. 폰·태블릿에서는 처리할 수 없습니다.' },
  en: { title: 'Git', no_flow: 'Open a flow first.', view_content: 'View content', card_handled_mobile: 'This conflict is handled on the PC screen, in that card\'s \'Merge · Conflict\' tab. It cannot be handled on a phone or tablet.' },
  ja: { title: 'Git', no_flow: '先にフローを選んでください。', view_content: '内容を見る', card_handled_mobile: 'この競合は PC 画面で、そのカードの「マージ · 競合」タブで処理します。スマートフォン・タブレットでは処理できません。' },
})
</script>

<style scoped>
.mpane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mgit-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.mgit-station {
  display: flex;
  align-items: center;
  gap: 10px;
  box-sizing: border-box;
  width: calc(100% - 24px);
  min-height: 52px;
  margin: 12px 12px 10px;
  padding: 8px 12px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-panel);
  color: var(--fg2-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.mgit-station svg {
  flex: none;
  width: 22px;
  height: 22px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.mgit-station-text {
  display: grid;
  flex: 1;
  min-width: 0;
}

.mgit-station-text > * {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mgit-station-text b {
  font-size: var(--fg2-fs-body);
}

.mgit-station-text small {
  color: var(--fg2-muted);
  font-size: var(--fg2-fs-sub);
}

.mgit-station-next {
  flex: none;
  color: var(--fg2-muted);
  font-size: 20px;
  line-height: 1;
}

.mgit-station:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}

.mgit-screen {
  position: fixed;
  inset: 0;
  z-index: 40;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  padding: var(--fg2-safe-top) var(--fg2-safe-right) var(--fg2-safe-bottom) var(--fg2-safe-left);
  outline: none;
  background: var(--fg2-bg);
}

.mgit-screen-body {
  flex: 1;
  min-height: 0;
}

.mpane-note {
  margin: 24px 16px;
  color: var(--fg2-text-3);
  font-size: var(--fg2-fs-body);
}
</style>
