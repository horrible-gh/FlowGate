import { describe, expect, it } from 'vitest'
import {
  DESIGNER_MENUS,
  NO_MENU_TARGETS,
  isMenuCommandEnabled,
  isSubmenuEnabled,
  type DesignerMenuEntry,
} from '@/features/designer/top/designerTop'

describe('designerTop menu model: work target', () => {
  const commands = DESIGNER_MENUS.flatMap((menu) => menu.entries).flatMap((entry) => (entry.kind === 'command' ? [entry.command] : []))

  // Targets are the Project context, a chosen Group and the open Flow.
  it('without any target only New Project / Open Project / Preferences / Close Designer, Reset Window Layout and Help stay enabled', () => {
    expect(commands.filter((command) => isMenuCommandEnabled(command, 'idle', NO_MENU_TARGETS))).toEqual([
      'project.new',
      'project.open',
      'designer.preferences',
      'designer.close',
      'window.reset-layout',
      'help.shortcuts',
      'help.guide',
      'help.about',
    ])
    // The run state cannot re-enable anything without a target.
    expect(isMenuCommandEnabled('run.stop', 'running', NO_MENU_TARGETS)).toBe(false)
  })

  it('with the Project context alone the Group / Flow commands and Project Close join; Group / Flow Close wait for theirs', () => {
    const projectOnly = { project: true, group: false, flow: false }
    expect(commands.filter((command) => isMenuCommandEnabled(command, 'idle', projectOnly))).toEqual([
      'project.new',
      'project.open',
      'project.close',
      'group.new',
      'group.open',
      'flow.new',
      'flow.open',
      'designer.preferences',
      'designer.close',
      'window.reset-layout',
      'help.shortcuts',
      'help.guide',
      'help.about',
    ])
    expect(isMenuCommandEnabled('group.close', 'idle', { project: true, group: true, flow: false })).toBe(true)
    expect(isMenuCommandEnabled('flow.close', 'idle', { project: true, group: false, flow: true })).toBe(true)
    expect(isMenuCommandEnabled('edit.undo', 'idle', { project: true, group: true, flow: false })).toBe(false)
  })

  // Re-run is never offered on a Graph Flow, so it stays off in every phase.
  it('with every target (the default) the run state alone decides, as before', () => {
    expect(commands.filter((command) => !isMenuCommandEnabled(command, 'idle'))).toEqual(['run.stop', 'run.rerun'])
    expect(commands.filter((command) => !isMenuCommandEnabled(command, 'idle', { project: true, group: true, flow: true }))).toEqual(['run.stop', 'run.rerun'])
    expect(commands.filter((command) => !isMenuCommandEnabled(command, 'running'))).toEqual(['run.next', 'run.all', 'run.rerun', 'run.validate'])
  })

  it('a subflow that cannot be run now shuts Next Step and Run All alone', () => {
    const shut = { project: true, group: true, flow: true, runShut: true }
    expect(commands.filter((command) => !isMenuCommandEnabled(command, 'idle', shut))).toEqual(['run.next', 'run.all', 'run.stop', 'run.rerun'])
  })

  it('submenus: recent Project always, recent Group / Flow with the Project context, density with the open Flow', () => {
    const subs = DESIGNER_MENUS.flatMap((menu) => menu.entries).filter(
      (entry): entry is DesignerMenuEntry => entry.kind === 'recent' || entry.kind === 'density',
    )
    expect(subs.map((entry) => isSubmenuEnabled(entry, NO_MENU_TARGETS))).toEqual([true, false, false, false])
    expect(subs.map((entry) => isSubmenuEnabled(entry, { project: true, group: false, flow: false }))).toEqual([true, true, true, false])
    expect(subs.every((entry) => isSubmenuEnabled(entry))).toBe(true)
  })
})
