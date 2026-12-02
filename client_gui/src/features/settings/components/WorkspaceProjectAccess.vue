<template>
  <section class="fgs-panel" data-panel="projects">
    <div class="fgs-phead">
      <span class="fgs-tico"><SettingsIcon name="folder" size="lg" /></span>
      <h2>{{ t('gui.settings.detail.project_access') }}</h2>
    </div>
    <div class="fgs-panel-body">
      <div class="fgs-card">
        <div class="fgs-card-h"><span class="fgs-tico sm"><SettingsIcon name="gear" /></span><b>{{ t('gui.settings.detail.default_access') }}</b></div>
        <div v-for="role in ROLES" :key="role" class="fgs-line" :data-default-role="role">
          <div class="k"><span class="fgs-pill" :class="rolePillClass(role)"><SettingsIcon :name="roleIcon(role)" size="sm" />{{ roleLabel(role) }}</span></div>
          <div class="v end">
            <div class="fgs-segment" role="radiogroup">
              <button
                v-for="level in ACCESS"
                :key="level"
                type="button"
                :class="{ on: detail.access.defaults[role] === level }"
                :title="t(`gui.settings.access_title.${level}`)"
                :disabled="!canManage || busy"
                :data-access="level"
                @click="saveDefault(role, level)"
              >
                <SettingsIcon :name="accessIcon(level)" size="sm" />{{ t(`gui.settings.access.${level}`) }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <div class="fgs-card">
        <div class="fgs-card-h">
          <span class="fgs-tico sm warn"><SettingsIcon name="user" /></span>
          <b>{{ t('gui.settings.detail.exceptions') }}</b>
          <span class="fgs-pill warn" data-testid="exception-count">{{ exceptionCount }}</span>
          <div class="fgs-push">
            <div class="fgs-chips">
              <button
                v-for="project in detail.projects"
                :key="project.project_id"
                type="button"
                class="fgs-chip"
                :class="{ on: project.project_id === selectedProject }"
                :data-project="project.project_id"
                @click="emit('update:selectedProject', project.project_id)"
              >
                <SettingsIcon v-if="project.project_id === selectedProject" name="folder" size="sm" />{{ project.project_name }}
              </button>
            </div>
          </div>
        </div>
        <p v-if="!detail.projects.length" class="fgs-empty">{{ t('gui.settings.detail.no_projects') }}</p>
        <div v-for="member in (selectedProject ? detail.members : [])" :key="member.user_id" class="fgs-line" :data-exception-member="member.user_id">
          <div class="k"><div class="fgs-who"><div class="fgs-av sm">{{ initials(member.username) }}</div><b>{{ member.username }}</b></div></div>
          <div class="v">
            <span class="fgs-pill" :class="rolePillClass(member.role)"><SettingsIcon :name="roleIcon(member.role)" size="sm" />{{ roleLabel(member.role) }}</span>
            <span class="fgs-spacer" />
            <span class="excmark"><span v-if="exceptionOf(member.user_id)" class="exc" :title="t('gui.settings.detail.exception')" /></span>
            <div class="fgs-segment" role="radiogroup">
              <button
                type="button"
                :class="{ on: !exceptionOf(member.user_id) }"
                :title="t('gui.settings.detail.role_default')"
                :disabled="!canManage || busy"
                data-access="default"
                @click="saveException(member.user_id, 'default')"
              >
                {{ t('gui.settings.detail.default_is', { access: t(`gui.settings.access.${detail.access.defaults[member.role]}`) }) }}
              </button>
              <button
                v-for="level in ACCESS"
                :key="level"
                type="button"
                :class="{ on: exceptionOf(member.user_id) === level }"
                :title="t(`gui.settings.access_title.${level}`)"
                :disabled="!canManage || busy"
                :data-access="level"
                @click="saveException(member.user_id, level)"
              >
                <SettingsIcon :name="accessIcon(level)" size="sm" />{{ t(`gui.settings.access.${level}`) }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Project roles of the teams added to this workspace (the project's team-roles). -->
      <div v-if="teamList.length && selectedProject && (canManage || teamRolesReady)" class="fgs-card" data-testid="team-project-roles">
        <div class="fgs-card-h">
          <span class="fgs-tico sm teal"><SettingsIcon name="users" /></span>
          <b>{{ t('gui.settings.ws_team.project_roles') }}</b>
          <span class="fgs-muted">{{ projectName(selectedProject) }}</span>
        </div>
        <p v-if="teamRolesError" class="fgs-error" role="alert">{{ teamRolesError }}</p>
        <div v-for="team in teamList" :key="team.team_id" class="fgs-line" :class="{ dim: !isOn(team.is_active) }" :data-team-project-role="team.team_id">
          <div class="k">
            <div class="fgs-who"><div class="fgs-av sm">{{ initials(team.name) }}</div><b>{{ team.name }}</b></div>
          </div>
          <div class="v end">
            <div class="fgs-segment" role="radiogroup">
              <button
                type="button"
                :class="{ on: !teamProjectRole(team.team_id) }"
                :disabled="!canManage || busy || !teamRolesReady"
                data-team-role="none"
                @click="saveTeamProjectRole(team, null)"
              >
                {{ t('gui.settings.ws_team.no_project_role') }}
              </button>
              <button
                v-for="role in PROJECT_ROLE_IDS"
                :key="role"
                type="button"
                :class="{ on: teamProjectRole(team.team_id) === role }"
                :disabled="!canManage || busy || !teamRolesReady || !isOn(team.is_active)"
                :data-team-role="role"
                @click="saveTeamProjectRole(team, role)"
              >
                {{ t(`gui.settings.project_roles.${role}`) }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
// The workspace settings' project access tab (moved out of views/WorkspaceDetailView.vue): each role's default access, the
// per-person exceptions of the picked project, and the project roles of the teams added to the workspace. Every change
// goes through the screen's common change path (preview → impact dialog → apply), which the screen passes in.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import SettingsIcon from '../SettingsIcon.vue'
import type { ChangeSpec } from './useChangeFlow'
import { accessIcon, isOn, roleIcon, rolePillClass } from './workspaceLabels'
import { assignProjectTeamRole, listProjectTeamRoles, revokeProjectTeamRole, setDefaultAccess, setProjectAccess } from '../api'
import { initials } from '../format'
import {
  PROJECT_ROLE_IDS,
  type ProjectAccess,
  type ProjectRoleId,
  type ProjectTeamRole,
  type WorkspaceDetail,
  type WorkspaceRole,
  type WorkspaceTeam,
} from '../types'

const ROLES: WorkspaceRole[] = ['owner', 'admin', 'member']
const ACCESS: ProjectAccess[] = ['admin', 'dev', 'review', 'none']

const props = defineProps<{
  workspaceId: string
  detail: WorkspaceDetail
  canManage: boolean
  busy: boolean
  teamList: WorkspaceTeam[]
  /** One access change whose answer is the fresh detail (the screen keeps it). */
  apply: (spec: ChangeSpec<WorkspaceDetail>) => Promise<boolean>
  /** One change whose answer is not used; `message` is the toast once it is applied. */
  runChange: (spec: ChangeSpec<unknown>, message: string) => Promise<boolean>
  userName: (userId: string) => string
  projectName: (projectId: string) => string
  /** The project whose exceptions and team roles show; kept by the screen so it survives a tab switch. */
  selectedProject: string | null
}>()
const emit = defineEmits<{ 'update:selectedProject': [projectId: string] }>()
const { t } = useI18n()

const roleLabel = (role: WorkspaceRole) => t(`gui.settings.roles.${role}`)

const exceptionCount = computed(() =>
  (props.detail.access.exceptions ?? []).filter((e) => e.project_id === props.selectedProject).length,
)

function exceptionOf(userId: string): ProjectAccess | null {
  return props.detail.access.exceptions.find((e) => e.project_id === props.selectedProject && e.user_id === userId)?.access ?? null
}

function saveDefault(role: WorkspaceRole, level: ProjectAccess) {
  if (props.detail.access.defaults[role] === level) return
  void props.apply({ title: t('gui.settings.ws_change.default', { role: roleLabel(role), access: t(`gui.settings.access.${level}`) }), request: setDefaultAccess(props.workspaceId, { [role]: level }), confirmEmpty: true })
}

function saveException(userId: string, level: ProjectAccess | 'default') {
  const project = props.selectedProject
  if (!project) return
  const current = exceptionOf(userId)
  if ((level === 'default' && !current) || current === level) return
  void props.apply({ title: t('gui.settings.ws_change.exception', { name: props.userName(userId), project: props.projectName(project) }), request: setProjectAccess(props.workspaceId, project, userId, level), confirmEmpty: true })
}

// team project roles of the selected project (the existing /rbac/projects/{id}/team-roles)
const teamRoles = ref<ProjectTeamRole[]>([])
const teamRolesLoaded = ref(false)
const teamRolesError = ref<string | null>(null)
/** The project `teamRoles` belong to. */
const teamRolesFor = ref<string | null>(null)
let teamRolesSeq = 0

/** The roles shown are the selected project's own: nothing shows or saves until its answer arrives. */
const teamRolesReady = computed(() => teamRolesLoaded.value && !!props.selectedProject && teamRolesFor.value === props.selectedProject)

async function loadTeamRoles() {
  const project = props.selectedProject
  const seq = ++teamRolesSeq
  teamRolesError.value = null
  if (teamRolesFor.value !== project) {
    // another project: drop the previous project's roles at once
    teamRoles.value = []
    teamRolesLoaded.value = false
    teamRolesFor.value = null
  }
  if (!project || !props.teamList.length) {
    teamRoles.value = []
    teamRolesLoaded.value = false
    teamRolesFor.value = null
    return
  }
  try {
    const found = await listProjectTeamRoles(project)
    if (seq !== teamRolesSeq) return
    teamRoles.value = found
    teamRolesFor.value = project
    teamRolesLoaded.value = true
  } catch (err) {
    if (seq !== teamRolesSeq) return
    teamRoles.value = []
    teamRolesLoaded.value = false
    teamRolesFor.value = null
    teamRolesError.value = err instanceof Error ? err.message : String(err)
  }
}

const teamProjectRole = (teamId: string): string | null =>
  teamRolesReady.value ? teamRoles.value.find((r) => r.team_id === teamId)?.role_id ?? null : null

async function saveTeamProjectRole(team: WorkspaceTeam, roleId: ProjectRoleId | null) {
  const project = props.selectedProject
  if (!project || !props.canManage || !teamRolesReady.value || teamRolesFor.value !== project) return
  const current = teamProjectRole(team.team_id)
  if (current === roleId) return
  const roleText = roleId ? t(`gui.settings.project_roles.${roleId}`) : t('gui.settings.ws_team.no_project_role')
  const title = t('gui.settings.ws_team.project_role_title', { name: team.name, project: props.projectName(project), role: roleText })
  const request = roleId ? assignProjectTeamRole(project, team.team_id, roleId) : revokeProjectTeamRole(project, team.team_id)
  if (!(await props.runChange({ title, request, confirmEmpty: true }, t('gui.settings.ws_team.project_role_changed', { name: team.name })))) return
  await loadTeamRoles()
}

watch([() => props.selectedProject, () => props.teamList.length], () => void loadTeamRoles(), { immediate: true })
</script>

<style scoped src="../views/workspaceDetailView.css"></style>
