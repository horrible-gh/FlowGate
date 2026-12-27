<template>
  <ModalShell :open="open" size="sm" phone-full :aria-label="t('gui.settings.detail.add_member')" @close="emit('update:open', false)">
    <template #header><h2 class="fgs-modal-title">{{ t('gui.settings.detail.add_member') }}</h2></template>
    <div class="fgs-formfield">
      <div class="fgs-segment" role="radiogroup" data-testid="add-kind">
        <button type="button" :class="{ on: addKind === 'user' }" data-add-kind="user" @click="setAddKind('user')">
          <SettingsIcon name="user" size="sm" />{{ t('gui.settings.members.kind_user') }}
        </button>
        <button type="button" :class="{ on: addKind === 'team' }" data-add-kind="team" @click="setAddKind('team')">
          <SettingsIcon name="users" size="sm" />{{ t('gui.settings.members.kind_team') }}
        </button>
      </div>
    </div>
    <div v-if="addKind === 'team'" class="fgs-formfield">
      <span class="label">{{ t('gui.settings.members.kind_team') }}</span>
      <div class="candidates" role="listbox">
        <button
          v-for="team in teamCandidates"
          :key="team.team_id"
          type="button"
          class="candidate"
          role="option"
          :class="{ on: team.team_id === pickedTeam }"
          :aria-selected="team.team_id === pickedTeam"
          :data-team-candidate="team.team_id"
          @click="pickTeam(team.team_id)"
        >
          <span class="fgs-av sm">{{ initials(team.name) }}</span>
          <span><b>{{ team.name }}</b><small>{{ t('gui.settings.ws_team.people', { n: team.member_count }) }}</small></span>
        </button>
        <p v-if="teamCatalogLoading" class="fgs-muted">{{ t('gui.common.loading') }}</p>
        <p v-else-if="!teamCandidates.length" class="fgs-muted">{{ t('gui.settings.ws_team.no_team') }}</p>
      </div>
    </div>
    <div v-else class="fgs-formfield">
      <span class="label">{{ t('gui.settings.detail.user') }}</span>
      <label class="fgs-search" style="flex: none">
        <SettingsIcon name="search" class="fgs-search-icon" />
        <input v-model="candidateQuery" class="fgs-input" :placeholder="t('gui.settings.search_people')" data-testid="candidate-search" @input="searchCandidates" />
      </label>
      <div class="candidates" role="listbox">
        <button
          v-for="candidate in candidates"
          :key="candidate.user_id"
          type="button"
          class="candidate"
          role="option"
          :class="{ on: candidate.user_id === pickedCandidate }"
          :aria-selected="candidate.user_id === pickedCandidate"
          :data-candidate="candidate.user_id"
          @click="pickedCandidate = candidate.user_id"
        >
          <span class="fgs-av sm">{{ initials(candidate.username) }}</span>
          <span><b>{{ candidate.username }}</b><small>{{ candidate.email }}</small></span>
        </button>
        <p v-if="!candidates.length" class="fgs-muted">{{ t('gui.settings.no_match') }}</p>
      </div>
    </div>
    <div class="fgs-formfield">
      <span class="label">{{ t('gui.settings.detail.col_role') }}</span>
      <div class="fgs-chips">
        <button type="button" class="fgs-chip" :class="{ on: addRole === 'member' }" data-add-role="member" @click="addRole = 'member'">
          <SettingsIcon name="user" size="sm" />Member
        </button>
        <button type="button" class="fgs-chip" :class="{ on: addRole === 'admin' }" data-add-role="admin" @click="addRole = 'admin'">
          <SettingsIcon name="star" size="sm" />Admin
        </button>
      </div>
    </div>
    <p v-if="addKind === 'team' && pickedTeamEntry" class="fgs-hintline" data-testid="team-incoming">
      {{ t('gui.settings.ws_team.incoming', { n: pickedTeamEntry.member_count }) }}
    </p>
    <!-- The screen's own line for a person (its link to create an account). -->
    <slot v-if="addKind === 'user'" name="user-extra" />
    <p v-if="formError" class="fgs-error" role="alert">{{ formError }}</p>
    <template #footer>
      <div class="fgs-modal-actions">
        <button type="button" class="fgs-btn" @click="emit('update:open', false)">{{ t('gui.common.cancel') }}</button>
        <button type="button" class="fgs-btn pri" :disabled="busy || (addKind === 'team' ? !pickedTeam : !pickedCandidate)" data-testid="member-add-confirm" @click="submitAdd">
          {{ t('gui.settings.detail.add_confirm') }}
        </button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// The workspace screen's member add dialog (moved out of views/WorkspaceDetailView.vue): an existing person, or a team
// that is not in the workspace yet, as Member or Admin. The change runs through the screen's common change path, which
// the screen passes in; the people of a picked team go back to the screen so its impact dialog can name them.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModalShell from '@/components/ui/ModalShell.vue'
import SettingsIcon from '../SettingsIcon.vue'
import type { ChangeSpec } from './useChangeFlow'
import { isOn } from './workspaceLabels'
import { addMember, getTeamCatalogDetail, listMemberCandidates, listTeamCatalog, setWorkspaceTeam } from '../api'
import { initials } from '../format'
import type { MemberCandidate, TeamCatalogEntry, WorkspaceDetail, WorkspaceRole, WorkspaceTeam, WorkspaceTeamMember } from '../types'

const props = defineProps<{
  open: boolean
  workspaceId: string
  teamList: WorkspaceTeam[]
  busy: boolean
  formError: string | null
  /** A member change whose answer is the fresh detail (the screen keeps it). */
  apply: (spec: ChangeSpec<WorkspaceDetail>, message?: string) => Promise<boolean>
  /** A change whose answer is not the detail: the screen reads itself again. */
  applyAndReload: (spec: ChangeSpec<unknown>, message?: string) => Promise<boolean>
}>()
const emit = defineEmits<{
  'update:open': [open: boolean]
  'update:formError': [message: string | null]
  'update:teamPeople': [people: WorkspaceTeamMember[]]
}>()
const { t } = useI18n()

const roleLabel = (role: WorkspaceRole) => t(`gui.settings.roles.${role}`)

const candidateQuery = ref('')
const candidates = ref<MemberCandidate[]>([])
const pickedCandidate = ref<string | null>(null)
const addRole = ref<'member' | 'admin'>('member')
let searchSeq = 0

async function searchCandidates() {
  const seq = ++searchSeq
  try {
    const found = await listMemberCandidates(props.workspaceId, candidateQuery.value.trim())
    if (seq === searchSeq) candidates.value = found
  } catch (err) {
    if (seq === searchSeq) emit('update:formError', err instanceof Error ? err.message : String(err))
  }
}

// Each opening starts empty and lists the candidates for an empty search.
watch(() => props.open, (open) => {
  if (!open) return
  candidateQuery.value = ''
  pickedCandidate.value = null
  addRole.value = 'member'
  addKind.value = 'user'
  pickedTeam.value = null
  pickedTeamPeople.value = []
  emit('update:formError', null)
  void searchCandidates()
})

// add a team: the enabled teams not yet in this workspace
const addKind = ref<'user' | 'team'>('user')
const teamCatalog = ref<TeamCatalogEntry[]>([])
const teamCatalogLoading = ref(false)
const pickedTeam = ref<string | null>(null)
const pickedTeamPeople = ref<WorkspaceTeamMember[]>([])
let teamPickSeq = 0
watch(pickedTeamPeople, (people) => emit('update:teamPeople', people))

const teamCandidates = computed(() => {
  const added = new Set(props.teamList.map((team) => team.team_id))
  return teamCatalog.value.filter(
    (team) => isOn(team.is_active) && !added.has(team.team_id) && !team.workspaces.some((w) => w.workspace_id === props.workspaceId),
  )
})
const pickedTeamEntry = computed(() => teamCandidates.value.find((team) => team.team_id === pickedTeam.value) ?? null)

async function setAddKind(kind: 'user' | 'team') {
  if (addKind.value === kind) return
  addKind.value = kind
  emit('update:formError', null)
  if (kind !== 'team') return
  teamCatalogLoading.value = true
  try {
    teamCatalog.value = await listTeamCatalog()
  } catch (err) {
    teamCatalog.value = []
    emit('update:formError', err instanceof Error ? err.message : String(err))
  } finally {
    teamCatalogLoading.value = false
  }
}

/** Pick a team; its people are read too so the impact dialog can name them. */
async function pickTeam(teamId: string) {
  pickedTeam.value = teamId
  pickedTeamPeople.value = []
  const seq = ++teamPickSeq
  try {
    const found = await getTeamCatalogDetail(teamId)
    if (seq === teamPickSeq) pickedTeamPeople.value = found.members ?? []
  } catch {
    // Names fall back to the user ID in the dialog; adding still works.
  }
}

async function submitAdd() {
  if (addKind.value === 'team') {
    const team = pickedTeamEntry.value
    if (!team) return
    const role = addRole.value
    if (await props.applyAndReload(
      { title: t('gui.settings.ws_team.add_title', { name: team.name, role: roleLabel(role) }), request: setWorkspaceTeam(props.workspaceId, team.team_id, role), confirmEmpty: true },
      t('gui.settings.ws_team.added', { name: team.name }),
    )) {
      emit('update:open', false)
    }
    return
  }
  const picked = candidates.value.find((c) => c.user_id === pickedCandidate.value)
  if (!picked) return
  if (await props.apply({ title: t('gui.settings.ws_change.add', { name: picked.username }), request: addMember(props.workspaceId, picked.user_id, addRole.value) }, t('gui.settings.detail.added', { name: picked.username }))) {
    emit('update:open', false)
  }
}
</script>

<style scoped src="../views/workspaceDetailView.css"></style>
