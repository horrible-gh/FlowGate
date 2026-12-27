import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useSettingsAccessNotice } from '../access'
import { AGENT_STATE_TONE, agentState, agentStateSub, capMissing, needsAttention } from '../agentState'
import { listSystemAgents } from '../api'
import type { SettingsIconName } from '../icons'
import { useSettingsMenu, type SettingsScopeKey } from '../settingsMenu'
import type { SystemAgent } from '../types'

// What the settings overview shows, read once for both of its screens: the PC's (../views/SettingsHubView.vue) and the
// phone's first settings screen (app/mobile). Which Agents need a look, the scopes with the screens offered in each,
// and why a refused address landed here.

export interface AttentionItem {
  key: string
  id: string
  tone: 'warn' | 'bad' | 'info'
  icon: SettingsIconName
  title: string
  sub: string
}

export interface ScopeCard {
  key: SettingsScopeKey
  icon: SettingsIconName
  title: string
  sub: string
  tags: string[]
  to: string
}

const SCOPES: { key: SettingsScopeKey; icon: SettingsIconName }[] = [
  { key: 'me', icon: 'user' },
  { key: 'manage', icon: 'users' },
  { key: 'project', icon: 'folder' },
  { key: 'system', icon: 'server' },
]

export function useSettingsHub() {
  const { t, locale } = useI18n()
  const router = useRouter()
  const menu = useSettingsMenu()
  const { notice, clearNotice } = useSettingsAccessNotice()

  // ── Needs attention: only for users who can open System Agents (system administrators) ──
  const showAttention = computed(() => menu.value.some((page) => page.routeName === 'settings-system-agents'))
  const agentList = ref<SystemAgent[] | null>(null)
  const attentionError = ref('')
  let alive = true

  async function loadAttention() {
    attentionError.value = ''
    try {
      const list = await listSystemAgents()
      if (!alive || !showAttention.value) return
      agentList.value = Array.isArray(list) ? list : []
    } catch (err) {
      if (!alive || !showAttention.value) return
      attentionError.value = err instanceof Error ? err.message : String(err)
    }
  }

  const attention = computed<AttentionItem[]>(() => {
    if (!showAttention.value) return []
    const where = t('gui.settings.hub.attention_where')
    return (agentList.value ?? []).filter(needsAttention).flatMap((a) => {
      const items: AttentionItem[] = []
      const state = agentState(a)
      const tone = AGENT_STATE_TONE[state]
      const title = `${a.name} ${t(`gui.settings.agents.state.${state}`)}`
      const sub = `${where} · ${agentStateSub(a, t, locale.value)}`
      if (state === 'pending' || state === 'reenroll') items.push({ key: `${a.agent_id}:state`, id: a.agent_id, tone: 'warn', icon: 'key', title, sub })
      else if (tone === 'bad') items.push({ key: `${a.agent_id}:state`, id: a.agent_id, tone: 'bad', icon: 'alert', title, sub })
      else if (state === 'offline') items.push({ key: `${a.agent_id}:state`, id: a.agent_id, tone: 'warn', icon: 'power', title, sub })
      if (capMissing(a, 'ai_cli') && tone !== 'bad') {
        items.push({
          key: `${a.agent_id}:caps`,
          id: a.agent_id,
          tone: 'info',
          icon: 'info',
          title: `${a.name} · ${t('gui.agent_capacity.cli_missing')}`,
          sub: where,
        })
      }
      return items
    })
  })

  function openAgent(id: string) {
    void router.push({ path: '/settings/system/agents', query: { agent: id } })
  }

  onMounted(() => {
    if (showAttention.value) void loadAttention()
  })

  // The notice belongs to the move that was refused; leaving the overview drops it.
  onBeforeUnmount(() => {
    alive = false
    clearNotice()
  })

  const cards = computed<ScopeCard[]>(() =>
    SCOPES.flatMap((scope) => {
      const pages = menu.value.filter((page) => page.scope === scope.key)
      if (!pages.length) return []
      return [{
        key: scope.key,
        icon: scope.icon,
        title: t(`gui.settings.scope.${scope.key}`),
        sub: t(`gui.settings.scope_sub.${scope.key}`),
        tags: pages.map((page) => t(page.labelKey)),
        to: pages[0].path,
      }]
    }),
  )

  return { notice, clearNotice, showAttention, agentList, attentionError, loadAttention, attention, openAgent, cards }
}
