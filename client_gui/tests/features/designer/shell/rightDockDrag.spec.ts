import { beforeEach, describe, expect, it } from 'vitest'
import { moveTool, rightDockTools, setFloating } from '@/features/designer/shell/rightDockTools'
import { dragTab, mountRightDock, prepareRightDock, tabKeys, windowOf } from '@testkit/seed/features/designer/shell/rightDockScreen'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  prepareRightDock()
})

const FULL_ORDER = ['conversation', 'palette', 'git', 'file']

describe('right Dock tab drag', () => {
  it('puts a tab dropped just off the row (5px below it) into a window, not back in the row', async () => {
    await mountRightDock('conversation')

    await dragTab('git', 1100, 45)
    expect(rightDockTools.order).toEqual(FULL_ORDER)
    expect(rightDockTools.floating).toEqual(['git', 'file'])
    expect(windowOf('git')).not.toBeNull()
  })

  it('moves nothing when a drop leaves the tabs as they are on screen (a lone tab dropped on its own place)', async () => {
    // Palette and Git are out in windows and File is closed, so the Conversation is the only tab.
    setFloating('palette', true)
    setFloating('git', true)
    await mountRightDock('conversation')
    expect(tabKeys()).toEqual(['conversation'])

    await dragTab('conversation', 1050, 20)
    expect(rightDockTools.order).toEqual(FULL_ORDER)

    // Palette and Git come back in the places they had.
    setFloating('palette', false)
    setFloating('git', false)
    await settle()
    expect(tabKeys()).toEqual(['conversation', 'palette', 'git'])
  })

  it('keeps the places of the tools out in a window when a drop leaves the tabs as they are', async () => {
    moveTool('git', 1)
    setFloating('git', true)
    await mountRightDock('conversation')
    expect(tabKeys()).toEqual(['conversation', 'palette'])

    // Palette dropped after the last tab, where it already is.
    await dragTab('palette', 1290, 20)
    expect(rightDockTools.order).toEqual(['conversation', 'git', 'palette', 'file'])

    // A drop that does change the row still moves the tool in the full order.
    await dragTab('palette', 1010, 20)
    expect(rightDockTools.order).toEqual(['palette', 'conversation', 'git', 'file'])
  })

  it('reorders a tab dropped inside the row', async () => {
    await mountRightDock()

    await dragTab('conversation', 1290, 20)
    expect(rightDockTools.order).toEqual(['palette', 'git', 'conversation', 'file'])
    expect(tabKeys()).toEqual(['palette', 'git', 'conversation'])
  })
})
