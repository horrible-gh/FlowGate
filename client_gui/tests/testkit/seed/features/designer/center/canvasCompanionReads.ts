import { apiFake } from '@testkit/network/apiFake'

/** The Canvas activity and Git-status reads when its graph itself comes from an injected source. */
export function serveIdleCanvasCompanions(projectId = 'p'): void {
  apiFake.on('GET /api/v1/ai-invoke/active', (request) => apiFake.ok({ ok: true, active: false, group_id: request.query.group_id }))
  apiFake.on('GET /api/v1/ai-invoke/project-activity', apiFake.ok({ ok: true, flows: [] }))
  apiFake.on(`GET /api/v1/projects/${projectId}/git/status`, apiFake.ok({ ok: true, status: { enabled: false, slots: [] } }))
}
