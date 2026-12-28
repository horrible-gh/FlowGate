import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { loadRouteLocation } from 'vue-router'
import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { rawProject } from '@testkit/seed/app/projectEntryReplies'
import { openShellAt, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { SESSION_TREES, activeTabId, seedSession, sessionTab, tabIds } from '@testkit/seed/features/designer/shell/designerSessionScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { questionItem, serveQuestionDocument } from '@testkit/seed/features/notifications/questionReplies'
import { qnaFieldOf, qnaInWindow, qnaOptionsOf, qnaWindowText, qnaWrite } from '@testkit/seed/features/qna/qnaWindowScreen'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// [Open Flow] of a question window, on the real App with the real Designer.

const ALPHA_TAB = sessionTab('p.ui.0001', 'Designer v0.2')
const BETA_FLOW = 'q.m.0001'
const BETA_DOC = `${BETA_FLOW}.0001-T`
const betaTarget = {
  projectId: 'q', flowId: BETA_FLOW, docId: BETA_DOC, docType: 'T', readOnly: null,
  cardDocuments: [{ slot: 'instruction', docType: 'T', author: 'human' as const, docId: BETA_DOC, title: 'Beta task', status: 'open', docReviewStatus: null, hasBody: true, bodyState: null }],
}

beforeEach(() => {
  scrollIntoViewCapture()
  prepareShell({ trees: SESSION_TREES })
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: ['p', 'q'].map(rawProject) }))
  serveQuestionDocument({ items: [questionItem(42, 7, { options: [{ id: 'o1', label: 'Yes' }, { id: 'o2', label: 'No' }] })] })
  signedIn({ username: 'test' })
})

/** The Dashboard with a question of Beta open and an answer half written; the Designer was left with Alpha's Flow. */
async function openQuestionOutsideDesigner() {
  seedSession({ tabs: [ALPHA_TAB], activeFlowId: ALPHA_TAB.flowId })
  const { wrapper, router } = await openShellAt('/', { designer: true })
  await (await import('@/core/auth/currentUser')).loadCurrentUser()
  await loadRouteLocation(router.resolve('/designer'))
  const { openQnaWindow } = await import('@/features/qna/useQnaWindows')
  openQnaWindow(betaTarget, 42, null, { flowName: 'Beta Flow', projectName: 'Beta' })
  await settle(3)
  await qnaWrite(42, 'half written')
  await qnaOptionsOf(42)[1]!.trigger('click')
  return { wrapper, router }
}

const pressOpenFlow = () => qnaInWindow(42, '[data-test="qna-window-open-flow"]').trigger('click')
const draft = () => [qnaFieldOf(42).value, qnaOptionsOf(42)[1]!.attributes('aria-pressed')]
const openTabs = (wrapper: VueWrapper) => [tabIds(wrapper), activeTabId(wrapper)]

describe('Open Flow of a question of another project', () => {
  it('goes to the Designer, opens the Flow beside the saved tabs once, and keeps the answer being written', async () => {
    const { wrapper } = await openQuestionOutsideDesigner()
    await pressOpenFlow()
    await waitForDesignerShell(wrapper)
    await waitUntil(() => { expect(openTabs(wrapper)).toEqual([[ALPHA_TAB.flowId, BETA_FLOW], BETA_FLOW]) })
    await settle(6)
    expect(draft()).toEqual(['half written', 'true'])

    await pressOpenFlow()
    await settle(6)
    expect(openTabs(wrapper)).toEqual([[ALPHA_TAB.flowId, BETA_FLOW], BETA_FLOW])
    expect(draft()).toEqual(['half written', 'true'])
  })

  it('stays where the person is and raises no common box when the Flow may not be seen', async () => {
    apiFake.on('GET /api/v1/flows/:id/archive', httpError(403, { ok: false, error: { code: 'flow_access_denied', message: 'm' } }))
    const { wrapper, router } = await openQuestionOutsideDesigner()

    await pressOpenFlow()
    await settle(6)
    expect(qnaWindowText(42, 'qna-window-open-flow-failure')).toBe('이 플로우를 볼 권한이 없어 열 수 없습니다.')
    expect(router.currentRoute.value.path).toBe('/')
    expect(wrapper.find('[data-test="designer-shell"]').exists()).toBe(false)
    expect(document.body.querySelector('[data-test="forbidden-notice"]')).toBeNull()
    expect(draft()).toEqual(['half written', 'true'])
  })
})
