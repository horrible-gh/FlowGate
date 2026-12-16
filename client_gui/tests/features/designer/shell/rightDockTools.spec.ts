import { beforeEach, describe, expect, it } from 'vitest'
import {
  closeTool,
  dockedTools,
  floatingFromField,
  floatingToField,
  floatingTools,
  focusFloatingTool,
  moveTool,
  openFile,
  orderFromField,
  orderToField,
  resetRightDockTools,
  rightDockTools,
  setFloating,
  shownDockTab,
  shownDockTool,
} from '@/features/designer/shell/rightDockTools'
import { hiddenTabs } from '@/features/settings/preferences/designerViewSettings'
import { prepareRightDock } from '@testkit/seed/features/designer/shell/rightDockScreen'

const DEFAULT_ORDER = ['conversation', 'palette', 'git', 'file']

beforeEach(() => {
  prepareRightDock()
})

describe('right tools state', () => {
  it('starts with the default order, only File floating and closed', () => {
    expect(rightDockTools.order).toEqual(DEFAULT_ORDER)
    expect(rightDockTools.floating).toEqual(['file'])
    expect(rightDockTools.fileOpen).toBe(false)
    expect(dockedTools()).toEqual(['conversation', 'palette', 'git'])
    expect(floatingTools()).toEqual([])
  })

  it('moves, floats, closes and opens', () => {
    moveTool('git', 0)
    expect(rightDockTools.order).toEqual(['git', 'conversation', 'palette', 'file'])
    setFloating('palette', true)
    expect(rightDockTools.floating).toEqual(['palette', 'file'])
    expect(dockedTools()).toEqual(['git', 'conversation'])

    closeTool('conversation')
    expect(hiddenTabs.conversation).toBe(true)
    expect(dockedTools()).toEqual(['git'])
    expect(shownDockTool('conversation')).toBe('git')

    openFile()
    expect(floatingTools()).toEqual(['palette', 'file'])
    expect(rightDockTools.focus.key).toBe('file')
    closeTool('file')
    expect(rightDockTools.fileOpen).toBe(false)
    expect(hiddenTabs.file).toBe(false)

    resetRightDockTools()
    expect(rightDockTools.order).toEqual(DEFAULT_ORDER)
    expect(rightDockTools.floating).toEqual(['file'])
  })

  it('tells the Window menu the tab really shown and brings a tool out in a window forward', () => {
    expect(shownDockTab('conversation')).toBe('conversation')
    setFloating('conversation', true)
    expect(shownDockTab('conversation')).toBe('palette')

    const before = rightDockTools.focus.seq
    expect(focusFloatingTool('conversation')).toBe(true)
    expect(rightDockTools.focus).toEqual({ key: 'conversation', seq: before + 1 })
    expect(focusFloatingTool('git')).toBe(false)
    closeTool('conversation')
    expect(focusFloatingTool('conversation')).toBe(false)
    expect(rightDockTools.focus.seq).toBe(before + 1)

    for (const tool of ['palette', 'git'] as const) setFloating(tool, true)
    expect(shownDockTab('conversation')).toBeNull()
  })

  it('reads and writes the two stored fields, with defaults for anything strange', () => {
    expect(orderToField(['file', 'git', 'palette', 'conversation'])).toBe('file,git,palette,conversation')
    expect(orderFromField('file,git,palette,conversation')).toEqual(['file', 'git', 'palette', 'conversation'])
    for (const bad of ['git,git,palette,file', 'conversation,palette,git', 'a,b,c,d', '', null, 3]) {
      expect(orderFromField(bad), String(bad)).toEqual(DEFAULT_ORDER)
    }

    expect(floatingToField(['file', 'conversation'])).toBe('conversation,file')
    expect(floatingToField([])).toBe('')
    expect(floatingFromField('')).toEqual([])
    expect(floatingFromField('file,git')).toEqual(['git', 'file'])
    for (const bad of ['git,git', 'chat', ',', undefined]) {
      expect(floatingFromField(bad), String(bad)).toEqual(['file'])
    }
  })
})
