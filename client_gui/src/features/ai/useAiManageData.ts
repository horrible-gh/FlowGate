import { useAiProvidersChanged } from '@shared/aiProvidersChanged'
import { computed, onScopeDispose, ref, watch, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { fetchMyAi, fetchVisibleSystemAi, listAiGroups } from './api'
import type { AiManageTab } from './manage/aiManageTabs'
import type { AiGroup, ProviderItem } from './types'

// Only evaluation and groups read the screen's data; the list, Other settings and Policy load their own.
const needsData = (tab: AiManageTab) => tab === 'evaluation' || tab === 'groups'

/** What AI evaluation and AI groups read, for the PC screen (AiSettingsView) and the phone's AI management. */
export function useAiManageData(activeTab: Readonly<Ref<AiManageTab>>) {
  const { t } = useI18n({ useScope: 'global' })

  const loading = ref(false)
  const loaded = ref(false)
  const error = ref<string | null>(null)

  // The AI evaluation and groups can use: every enabled system AI.
  const systemProviders = ref<ProviderItem[]>([])
  // my own AI (My AI), offered in my own groups and in evaluations. A failed read leaves them out; groups still load.
  const ownProviders = ref<ProviderItem[]>([])
  const groups = ref<AiGroup[]>([])
  const sectionErrors = ref<{ groups?: string | null }>({})

  let requestEpoch = 0

  const activeProviders = computed<ProviderItem[]>(() =>
    systemProviders.value.filter((p) => p.enabled !== false)
  )
  const activeOwnProviders = computed<ProviderItem[]>(() =>
    ownProviders.value.filter((p) => p.enabled !== false && p.owner_scope !== 'system')
  )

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
    activeTab,
    (tab) => {
      if (needsData(tab) && !loaded.value && !loading.value) void loadData()
    },
    { immediate: true }
  )

  return { loading, loaded, error, groups, sectionErrors, activeProviders, activeOwnProviders, loadData }
}
