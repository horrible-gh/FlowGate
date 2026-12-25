// which Flows of a Project are running or chatting, in one read (the mobile project tree's marks, the open tabs' chat marks).
import { getRequest } from '@shared/api'

export type ProjectFlowRunStatus = 'running' | 'paused' | 'stopping'

export interface ProjectFlowActivity {
  groupId: string
  runStatus: ProjectFlowRunStatus | null
  chatRunning: boolean
}

const RUN_STATUSES: ReadonlySet<string> = new Set(['running', 'paused', 'stopping'])

export async function readProjectFlowActivity(projectId: string): Promise<ProjectFlowActivity[]> {
  const { data } = await getRequest<{ ok?: boolean; flows?: unknown }>('/api/v1/ai-invoke/project-activity', { project_id: projectId })
  if (data?.ok !== true || !Array.isArray(data.flows)) throw new Error('Invalid project activity response')
  return data.flows.flatMap((raw: any) => {
    if (typeof raw?.group_id !== 'string' || !raw.group_id) return []
    const runStatus = typeof raw.run_status === 'string' && RUN_STATUSES.has(raw.run_status) ? raw.run_status as ProjectFlowRunStatus : null
    return [{ groupId: raw.group_id, runStatus, chatRunning: raw.chat_running === true }]
  })
}
