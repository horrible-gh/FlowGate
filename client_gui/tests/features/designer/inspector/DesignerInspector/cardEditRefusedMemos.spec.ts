import { beforeEach, describe, expect, it } from 'vitest'
import { closeAllCardMemoWindows, openCardMemoWindow } from '@/features/designer/inspector/features/cardMemo/useCardMemoWindows'
import { mountCardFrame, serveCardLinesOnly } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { VIEWER_SENTENCE, grantDeveloper, grantViewer } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardEditRefused'
import { memoByTest, memoIsDisabled } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoScreen'
import { PLACED_FLOW, placedCard, placedGraph } from '@testkit/seed/features/designer/inspector/placedCards'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

const TASK = placedCard('task').node
const mountFrame = () => mountCardFrame(TASK, placedGraph(TASK))

beforeEach(() => {
  resetCapabilities()
  closeAllCardMemoWindows()
  serveCardLinesOnly()
})

describe('the card memos follow the document permissions (same screen)', () => {
  it('a viewer: the header memo button is off with the sentence; a developer has it on', async () => {
    grantViewer()
    const w = await mountFrame()
    expect(memoIsDisabled('designer-inspector-memo')).toBe(true)
    expect(memoByTest('designer-inspector-memo')!.getAttribute('title')).toBe(VIEWER_SENTENCE.ko)
    w.unmount()
    grantDeveloper()
    await mountFrame()
    expect(memoIsDisabled('designer-inspector-memo')).toBe(false)
  })

  it('a new memo window of a viewer: fields and the save button are off with the sentence', async () => {
    grantViewer()
    await mountFrame()
    openCardMemoWindow({ flowId: PLACED_FLOW, nodeKey: TASK.id }, null)
    await settle()
    expect(memoIsDisabled('card-memo-save')).toBe(true)
    expect(memoByTest('card-memo-save')!.getAttribute('title')).toBe(VIEWER_SENTENCE.ko)
    expect(memoIsDisabled('card-memo-title-input')).toBe(true)
  })
})
