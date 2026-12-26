<template>
  <div class="ai-settings-view">
    <!-- the same AI management tabs as the taskbar window (AiManagePanel), plus AI evaluation and AI groups. -->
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
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import type { TabItem } from '@/components/ui/Tabs.vue'
import AiEvaluationPanel from './evaluation/AiEvaluationPanel.vue'
import AiGroupsPanel from './groups/AiGroupsPanel.vue'
import AiManagePanel from './manage/AiManagePanel.vue'
import { parseAiManageTab, type AiManageTab } from './manage/aiManageTabs'
import { useAiManageData } from './useAiManageData'

const { t } = useI18n({ useScope: 'global' })
const route = useRoute()
const router = useRouter()

// "AI management": one screen that needs no project. The AI list, the
// evaluations and the groups all belong to the system, not to a project. AI list · AI evaluation ·
// AI groups · Other settings · Policy — the list, Other settings and Policy are the tabs the taskbar's AI management window shows.
const activeTab = ref<AiManageTab>('ai')

const extraTabs = computed<TabItem[]>(() => [
  { key: 'evaluation', label: t('gui.ai.tabs.evaluation') },
  { key: 'groups', label: t('gui.ai.tabs.groups') },
])

// Links from before "AI 관리" (overview / system-ai / my-ai / policy / providers) open the AI list;
// `question-policy` (before Policy) opens Policy.
function onTabChange(newTab: AiManageTab) {
  activeTab.value = newTab
  if (route.query.tab !== newTab) {
    void router.replace({ query: { ...route.query, tab: newTab } })
  }
}

watch(
  () => route.query.tab,
  (tabVal) => { activeTab.value = parseAiManageTab(tabVal) },
  { immediate: true }
)

const { loading, loaded, error, groups, sectionErrors, activeProviders, activeOwnProviders, loadData } = useAiManageData(activeTab)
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
