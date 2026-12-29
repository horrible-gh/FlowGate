import { describe, expect, it } from 'vitest'
import { listDifference, splitViolations } from '@testkit/rules/folderRules'
import { areaPrefixViolations, documentApiAreas, documentErrorNameViolations, documentSurfaceViolations, runtimeExports } from '@testkit/rules/publicSurface'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots
const DESIGNER = 'features/designer/index.ts'
const API_AREAS = documentApiAreas(srcRoot)
// The designer surface is the two explorers, the shell and the taskbar the workspace draws under its tabs; every other runtime export is listed as unexpected.
const designerSurface = (): string[] => listDifference(runtimeExports(srcRoot, DESIGNER), ['DesignerFileExplorer', 'DesignerShell', 'DesignerTaskbar', 'ProjectExplorer'])

// Established singular names and constants are listed one by one, so an area is never an open prefix bypass.
const ESTABLISHED_NAMES: Record<string, readonly string[]> = {
  attachmentRequests: [
    'ATTACHMENT_REQUEST_OPEN', 'attachmentRequestIsOpen', 'toAttachmentRequest', 'toAttachmentRequestGroup', 'toAttachmentRequestGroups',
    'attachmentRequestCounts', 'attachmentRequestPreview', 'attachmentRequestContent', 'attachmentRequestApprove', 'attachmentRequestReject',
    'ATTACHMENT_REQUEST_BULK_MAX', 'attachmentRequestDecideMany', 'ATTACHMENT_REQUEST_LIMIT_KEYS', 'attachmentRequestLimits',
    'attachmentRequestProjectSettings', 'attachmentRequestSystemSettings', 'attachmentRequestSaveSystemSettings', 'attachmentRequestSaveProjectSettings',
  ],
  cardCommands: ['toCardCommand', 'toCardCommandRunSummary', 'toCardCommandRun'],
  cardDocumentDecisions: ['cardDocumentDecisionWrite'],
  gateSettingsPresentation: ['checkTargetErrorKey', 'checkControlFailure', 'checkSettingsSummary', 'checkOperationErrorKey'],
  settings: ['KEEP_MERGE_TARGETS_QUERY'],
  settingsRoleValues: ['AI_ROLES', 'toAiRoleValue', 'aiRolePayload', 'toCardAiRoles'],
}

describe('feature public surfaces', () => {
  it.fails('product bug: the designer surface exports MergeWindows beyond the explorers and the shell', () => {
    expect(splitViolations(designerSurface(), /^unexpected: MergeWindows$/).known).toEqual([])
  })

  it('exposes the explorers, the shell and the taskbar of the designer at runtime and nothing else', () => {
    expect(splitViolations(designerSurface(), /^unexpected: MergeWindows$/).rest).toEqual([])
  })

  it('keeps the palette panel off the designer surface', () => {
    expect(runtimeExports(srcRoot, DESIGNER)).not.toContain('PalettePanel')
  })

  it('keeps the inspector frame off the designer surface', () => {
    expect(runtimeExports(srcRoot, DESIGNER)).not.toContain('DesignerInspector')
  })

  it('keeps the minimap off the designer surface', () => {
    expect(runtimeExports(srcRoot, DESIGNER)).not.toContain('DesignerMiniMap')
  })

  it('keeps the header, menu bar, toolbar and search off the designer surface', () => {
    const names = runtimeExports(srcRoot, DESIGNER)
    for (const name of ['DesignerHeader', 'DesignerMenuBar', 'DesignerToolbar', 'GlobalSearch']) expect(names, name).not.toContain(name)
  })

  it('exposes only the conversation panel and the pure line comparison at runtime', () => {
    expect(listDifference(runtimeExports(srcRoot, 'features/conversation/index.ts'), ['ConversationPanel', 'diffLines'])).toEqual([])
  })

  it('exposes only the git panel, the git station, bare and in its window, and the git settings button at runtime', () => {
    expect(listDifference(runtimeExports(srcRoot, 'features/git/index.ts'), ['DesignerGitPanel', 'GitStation', 'GitStationWindow', 'GitSettingsButton'])).toEqual([])
  })
})

describe('document feature public surface', () => {
  it('has the api file of every area (an extension may add more)', () => {
    expect(API_AREAS).toEqual(expect.arrayContaining(['check', 'document', 'kindSwitch', 'qa', 'review', 'settings', 'testSpec']))
  })

  it('re-exports every api file, the common error file and the edit session model, nothing else', () => {
    expect(documentSurfaceViolations(srcRoot, ['documentRead', 'toDocumentRecord', 'documentErrorOf'])).toEqual([])
  })

  it.each(API_AREAS)('every export of api/%s starts with its area', (area) => {
    expect(areaPrefixViolations(srcRoot, area, ESTABLISHED_NAMES[area] ?? [])).toEqual([])
  })

  it('starts every export of the common error file with `document`', () => {
    expect(documentErrorNameViolations(srcRoot)).toEqual([])
  })
})
