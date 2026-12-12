<template>
  <div class="ai-settings-view">
    <!-- v02test.0096 F96-3: the same AI management tabs as the taskbar window (AiManagePanel), plus AI evaluation and AI groups. -->
    <AiManagePanel
      :tab="activeTab"
      :extra-tabs="extraTabs"
      mode="page"
      @update:tab="onTabChange"
    >
      <!-- Full-screen loading only before the first data arrives: a refresh after an edit
           keeps the open tab (and its selection/dialog state) mounted. -->
      <div v-if="loading && !loaded" class="view-loading">
        <LoadingState :label="t('gui.common.loading')" />
      </div>

      <div v-else-if="error" class="view-error">
        <ErrorState
          :title="t('gui.ai.load_failed_title')"
          :message="error"
        >
          <template #action>
            <Button variant="secondary" @click="loadData">
              {{ t('gui.common.retry') }}
            </Button>
          </template>
        </ErrorState>
      </div>

      <main v-else class="view-content">
        <!-- Evaluation Tab -->
        <template v-if="activeTab === 'evaluation'">
          <AiEvaluationPanel
            :providers="activeProviders"
            :own-providers="activeOwnProviders"
            @changed="loadData"
          />
        </template>

        <!-- Groups Tab -->
        <template v-else-if="activeTab === 'groups'">
          <div v-if="sectionErrors.groups" class="view-error">
            <ErrorState
              :title="t('gui.ai.load_failed_title')"
              :message="sectionErrors.groups"
            >
              <template #action>
                <Button variant="secondary" @click="loadData">
                  {{ t('gui.common.retry') }}
                </Button>
              </template>
            </ErrorState>
          </div>
          <AiGroupsPanel
            v-else
            :providers="activeProviders"
            :own-providers="activeOwnProviders"
            :initial-groups="groups"
            @changed="loadData"
          />
        </template>
      </main>
    </AiManagePanel>
  </div>
</template>

<script setup lang="ts">
import { useAiProvidersChanged } from '@shared/aiProvidersChanged'
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import type { TabItem } from '@/components/ui/Tabs.vue'
import { fetchMyAi, fetchVisibleSystemAi, listAiGroups } from './api'
import type { AiGroup, ProviderItem } from './types'
import AiEvaluationPanel from './evaluation/AiEvaluationPanel.vue'
import AiGroupsPanel from './groups/AiGroupsPanel.vue'
import AiManagePanel from './manage/AiManagePanel.vue'
import { parseAiManageTab, type AiManageTab } from './manage/aiManageTabs'

const { t } = useI18n({ useScope: 'global' })
const route = useRoute()
const router = useRouter()

// "AI management": one screen that needs no project. The AI list, the
// evaluations and the groups all belong to the system, not to a project. v02test.0096 F96-3: AI list · AI evaluation ·
// AI groups · Other settings · Policy — the list, Other settings and Policy are the tabs the taskbar's AI management window shows.
const activeTab = ref<AiManageTab>('ai')

const loading = ref(false)
const loaded = ref(false)
const error = ref<string | null>(null)

// The AI evaluation and groups can use: every enabled system AI.
const systemProviders = ref<ProviderItem[]>([])
// F90-50: my own AI (My AI), offered in my own groups and in evaluations. A failed read leaves them out; groups still load.
const ownProviders = ref<ProviderItem[]>([])
const groups = ref<AiGroup[]>([])
const sectionErrors = ref<{ groups?: string | null }>({})

let requestEpoch = 0

const extraTabs = computed<TabItem[]>(() => [
  { key: 'evaluation', label: t('gui.ai.tabs.evaluation') },
  { key: 'groups', label: t('gui.ai.tabs.groups') },
])

const activeProviders = computed<ProviderItem[]>(() =>
  systemProviders.value.filter((p) => p.enabled !== false)
)
const activeOwnProviders = computed<ProviderItem[]>(() =>
  ownProviders.value.filter((p) => p.enabled !== false && p.owner_scope !== 'system')
)

// Only evaluation and groups read the screen's data; the list, Other settings and Policy load their own.
const needsData = (tab: AiManageTab) => tab === 'evaluation' || tab === 'groups'

// Links from before "AI 관리" (overview / system-ai / my-ai / policy / providers) open the AI list;
// `question-policy` (before Policy) opens Policy.
function onTabChange(newTab: AiManageTab) {
  activeTab.value = newTab
  if (route.query.tab !== newTab) {
    void router.replace({ query: { ...route.query, tab: newTab } })
  }
}

// Evaluation and groups list the usable AI, so they are reloaded after an edit in the list.
useAiProvidersChanged(() => { void loadData() })
onScopeDispose(() => { requestEpoch += 1 })

async function loadData() {
  const epoch = ++requestEpoch
  loading.value = true
  error.value = null
  // Not awaited: the groups screen never waits on (or fails with) the list of my own AI.
  fetchMyAi().then(
    (mine) => { if (epoch === requestEpoch) ownProviders.value = mine.providers ?? [] },
    () => { if (epoch === requestEpoch) ownProviders.value = [] },
  )

  try {
    const [systemRes, grpRes] = await Promise.allSettled([
      fetchVisibleSystemAi(),
      listAiGroups(),
    ])

    if (epoch !== requestEpoch) return

    systemProviders.value = systemRes.status === 'fulfilled' ? systemRes.value.providers ?? [] : []

    if (grpRes.status === 'fulfilled') {
      groups.value = grpRes.value
      sectionErrors.value = {}
    } else {
      groups.value = []
      sectionErrors.value = {
        groups: grpRes.reason instanceof Error && grpRes.reason.message ? grpRes.reason.message : t('gui.ai.groups.load_failed'),
      }
    }

    if (systemRes.status === 'rejected') {
      error.value = systemRes.reason instanceof Error && systemRes.reason.message ? systemRes.reason.message : t('gui.ai.request_failed.settings_load')
    }
    loaded.value = true
  } catch (err: unknown) {
    if (epoch === requestEpoch) {
      error.value = err instanceof Error && err.message ? err.message : t('gui.ai.request_failed.settings_load')
    }
  } finally {
    if (epoch === requestEpoch) {
      loading.value = false
    }
  }
}

watch(
  () => route.query.tab,
  (tabVal) => { activeTab.value = parseAiManageTab(tabVal) },
  { immediate: true }
)

watch(
  activeTab,
  (tab) => {
    if (needsData(tab) && !loaded.value && !loading.value) void loadData()
  },
  { immediate: true }
)
</script>

<style scoped>
.ai-settings-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 18px 24px 24px;
  overflow: hidden;
}

.view-loading,
.view-error {
  display: flex;
  align-items: center;
  justify-content: center;
  flex: 1;
}

.view-content {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}
</style>
