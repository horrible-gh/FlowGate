import { beforeEach, describe, expect, it } from 'vitest'
import { INSPECTOR_HOST } from '@/features/designer/inspector/inspectorHost'
import { mountApp } from '@testkit/mount/mountApp'
import { qnaOpenWindow } from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { QnaTabWithWindows } from '@testkit/seed/features/designer/inspector/features/qna/qnaWindowsHost'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { qnaFlow, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaWindowText } from '@testkit/seed/features/qna/qnaWindowScreen'
import { settle } from '@testkit/time/settle'

beforeEach(() => { qnaServer() })

describe('a question window opened from the Inspector', () => {
  it('shows the names the Designer knows the Flow and its project by', async () => {
    installInspectorFeatureMessages()
    projectEventFrames()
    const target = qnaTarget()
    const flowNames = (projectId: string, flowId: string) =>
      projectId === target.projectId && flowId === qnaFlow ? { flowName: 'Search', projectName: 'FileForge' } : { flowName: null, projectName: null }
    const { wrapper } = await mountApp(QnaTabWithWindows, { props: { target }, provide: { [INSPECTOR_HOST as symbol]: { request: () => {}, flowNames } } })
    await settle(3)
    await qnaOpenWindow(wrapper, 10)
    expect(qnaWindowText(10, 'qna-window-flow-name')).toBe('FileForge · F48(Search)')
  })
})
