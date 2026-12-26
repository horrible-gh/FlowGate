<template>
  <MoreScreen fill :title="group ?? t('title')" :back-label="t(group === null ? 'back' : 'up')" data-test="mobile-more-ai-manage" @back="back">
    <div class="more-manage is-ai">
      <MoreChips v-if="group === null" v-model="chip" :tabs="tabs" :label="t('title')" />
      <div class="more-manage-body" :data-body="tab">
        <AiProvidersPanel v-if="tab === 'ai'" compact />
        <AiOtherSettingsPanel v-else-if="tab === 'other'" />
        <template v-else-if="tab !== 'policy'">
          <LoadingState v-if="loading && !loaded" :label="tg('gui.common.loading')" />
          <ErrorState v-else-if="failure" :title="tg('gui.ai.load_failed_title')" :message="failure">
            <template #action>
              <Button variant="secondary" @click="loadData">{{ tg('gui.common.retry') }}</Button>
            </template>
          </ErrorState>
          <AiEvaluationPanel v-else-if="tab === 'evaluation'" compact :providers="activeProviders" :own-providers="activeOwnProviders" @changed="loadData" />
          <AiGroupsPanel
            v-else
            v-model:detail="group"
            compact
            :providers="activeProviders"
            :own-providers="activeOwnProviders"
            :initial-groups="groups"
            @changed="loadData"
          />
        </template>
        <!-- Policy stays mounted once opened: unsaved policy text survives a look at another part. -->
        <AiPolicyPanel v-if="policyOpened" v-show="tab === 'policy'" />
      </div>
    </div>
  </MoreScreen>
</template>

<script setup lang="ts">
// More › AI management: the AI list, evaluation, groups, other settings and policy of the PC's AI management. One group
// opens as its own level: back goes to the groups, then to More.
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import { parseAiManageTab, type AiManageTab } from '@/features/ai/manage/aiManageTabs'
import { useAiManageData } from '@/features/ai/useAiManageData'
import { useMobileMessages } from '../../mobileMessages'
import MoreChips from './MoreChips.vue'
import MoreScreen from './MoreScreen.vue'
import './moreManage.css'
import { useMoreWindows } from './useMoreWindows'

const AiProvidersPanel = defineAsyncComponent(() => import('@/features/ai/providers/AiProvidersPanel.vue'))
const AiEvaluationPanel = defineAsyncComponent(() => import('@/features/ai/evaluation/AiEvaluationPanel.vue'))
const AiGroupsPanel = defineAsyncComponent(() => import('@/features/ai/groups/AiGroupsPanel.vue'))
const AiOtherSettingsPanel = defineAsyncComponent(() => import('@/features/ai/manage/AiOtherSettingsPanel.vue'))
const AiPolicyPanel = defineAsyncComponent(() => import('@/features/ai/policy/AiPolicyPanel.vue'))

const emit = defineEmits<{ back: [] }>()

const TABS: readonly AiManageTab[] = ['ai', 'evaluation', 'groups', 'other', 'policy']

const t = useMobileMessages('more_ai', {
  ko: { title: 'AI 관리', back: '더보기로', up: 'AI 그룹으로', ai: '목록', evaluation: '평가', groups: '그룹', other: '기타 설정', policy: '방침' },
  en: { title: 'AI Management', back: 'Back to More', up: 'Back to AI groups', ai: 'List', evaluation: 'Evaluation', groups: 'Groups', other: 'Other settings', policy: 'Policy' },
  ja: { title: 'AI 管理', back: 'その他へ', up: 'AI グループへ', ai: '一覧', evaluation: '評価', groups: 'グループ', other: 'その他の設定', policy: '方針' },
})
const { t: tg } = useI18n()
useMoreWindows()

const tab = ref<AiManageTab>('ai')
const tabs = computed(() => TABS.map((key) => ({ key, label: t(key) })))
const chip = computed({ get: (): string => tab.value, set: (key: string) => { tab.value = parseAiManageTab(key) } })

const policyOpened = ref(false)
watch(tab, (key) => { if (key === 'policy') policyOpened.value = true })

const { loading, loaded, error, groups, sectionErrors, activeProviders, activeOwnProviders, loadData } = useAiManageData(tab)
const failure = computed(() => error.value || (tab.value === 'groups' ? sectionErrors.value.groups : null) || null)

/** The name of the open group; null = the groups' list. */
const group = ref<string | null>(null)
watch(failure, (message) => { if (message) group.value = null })

function back(): void {
  if (group.value !== null) group.value = null
  else emit('back')
}
</script>
