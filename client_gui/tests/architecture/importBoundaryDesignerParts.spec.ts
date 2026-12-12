import { describe, expect, it } from 'vitest'
import {
  directEntries, FORBIDDEN, importBugLines, importViolations, listDifference, NOT_ALLOWED, pathViolations, readFiles, readFolder, readSource, splitViolations, textViolations,
} from '@testkit/rules/folderRules'
import { importSpecifiers } from '@testkit/rules/importScan'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots
const DESIGNER = 'features/designer'
const PALETTE = `${DESIGNER}/palette`
const SHARED_PALETTE = 'features/palette'
const INSPECTOR = `${DESIGNER}/inspector`
const MINIMAP = `${DESIGNER}/minimap`

const FRAME_FILES = ['DesignerInspector.vue', 'InspectorHeader.vue', 'inspectorTabs.ts']
const frameFiles = () => readFiles(srcRoot, FRAME_FILES.map((name) => `${INSPECTOR}/${name}`))
const paletteFiles = () => readFolder(srcRoot, PALETTE, { recursive: false, extensions: /./ })
const minimapFiles = () => readFolder(srcRoot, MINIMAP, { recursive: false, extensions: /./ })

// A part that holds a screen only: no store, request, persistence or router.
const NO_RUNTIME_OWNER = /defineStore|localStorage|sessionStorage/

// The exact lines of each known bug. A line that is not listed here is a new violation and fails the plain check of its judgment.
const FRAME_HEADER = 'features/designer/inspector/InspectorHeader.vue'
const FRAME_IMPORT_BUG = importBugLines({
  [FRAME_HEADER]: ['@/features/project/cardIds', '../center/graph/cardStateView', '../center/canvas/AiUnavailableTip.vue'],
}, NOT_ALLOWED)
const FRAME_FEATURE_BUG = importBugLines({ [FRAME_HEADER]: ['@/features/project/cardIds'] }, FORBIDDEN)
const frameAllowedLines = () => importViolations(frameFiles(), {
  allowed: [
    /^vue$/,
    /^vue-i18n$/,
    /^\.\.\/\.\.\/\.\.\/components\/ui\/[A-Za-z]+\.vue$/,
    /^\.\/[A-Za-z]+(\.vue)?$/,
    /^\.\.\/\.\.\/palette\/flowNodeKinds$/,
    /^\.\.\/center\/graph\/flowGraph$/,
  ],
})

describe('designer palette part boundaries', () => {
  it('holds exactly the palette part files and the shared catalog files', () => {
    expect(listDifference(directEntries(srcRoot, PALETTE), ['PaletteAddDialog.vue', 'PaletteCard.vue', 'PalettePanel.vue'])).toEqual([])
    expect(listDifference(directEntries(srcRoot, SHARED_PALETTE), ['flowNodeKinds.ts', 'paletteCatalog.ts', 'paletteIcons.ts'])).toEqual([])
  })

  it('imports only vue, vue-i18n, ui primitives, its own files and the catalog', () => {
    expect(importViolations(paletteFiles(), {
      allowed: [
        /^vue$/,
        /^vue-i18n$/,
        /^\.\.\/\.\.\/\.\.\/components\/ui\/[A-Za-z]+\.vue$/,
        /^\.\/[A-Za-z]+(\.vue)?$/,
        /^@\/features\/palette\/(paletteCatalog|paletteIcons)$/,
      ],
    })).toEqual([])
  })

  it('keeps the catalog, the glyph table and the node kinds free of screens', () => {
    const files = readFiles(srcRoot, ['paletteCatalog.ts', 'paletteIcons.ts', 'flowNodeKinds.ts'].map((name) => `${SHARED_PALETTE}/${name}`))
    expect(importViolations(files, { forbidden: /\.vue$|^vue/ })).toEqual([])
  })

  it('owns no store, request, persistence, router, canvas drop or tool panel chrome', () => {
    const files = paletteFiles()
    expect(importViolations(files, { forbidden: /^pinia$|^axios$|^vue-router$|^@shared\/|@vue-flow|shell|Explorer/ })).toEqual([])
    expect(textViolations(files, [
      { pattern: new RegExp(`${NO_RUNTIME_OWNER.source}|@drop\\b|addEventListener\\(['"]drop`), reason: 'owner of state or of the drop' },
      { pattern: /role="tab"|ConversationPanel|GitPanel/, reason: 'tool panel chrome' },
    ])).toEqual([])
  })
})

describe('designer inspector frame boundaries', () => {
  it('keeps the frame, its header and the tab rules', () => {
    expect(pathViolations(srcRoot, { present: FRAME_FILES.map((name) => `${INSPECTOR}/${name}`) })).toEqual([])
  })

  it.fails('product bug: InspectorHeader.vue imports project/cardIds, center cardStateView and AiUnavailableTip beyond the frame contracts', () => {
    expect(splitViolations(frameAllowedLines(), FRAME_IMPORT_BUG).known).toEqual([])
  })

  it('imports only the allowed modules in the frame, apart from the three known imports', () => {
    expect(splitViolations(frameAllowedLines(), FRAME_IMPORT_BUG).rest).toEqual([])
  })

  it('keeps the tab rules free of imports', () => {
    expect(importSpecifiers(readSource(srcRoot, `${INSPECTOR}/inspectorTabs.ts`))).toEqual([])
  })

  it.fails('product bug: InspectorHeader.vue imports the feature module project/cardIds', () => {
    expect(splitViolations(importViolations(frameFiles(), { forbidden: /@\/features\// }), FRAME_FEATURE_BUG).known).toEqual([])
  })

  it('imports no feature module in the frame, apart from the known import', () => {
    expect(splitViolations(importViolations(frameFiles(), { forbidden: /@\/features\// }), FRAME_FEATURE_BUG).rest).toEqual([])
  })

  it('imports no store, request library, router, vue flow, shell or center session in the frame', () => {
    expect(importViolations(frameFiles(), { forbidden: /^pinia$|^axios$|^vue-router$|^@shared\/|@vue-flow|\/shell\/|designerCenterSession/ })).toEqual([])
  })

  it('owns no state or request and names no part panel in the frame', () => {
    expect(textViolations(frameFiles(), [
      { pattern: /defineStore|localStorage|sessionStorage|fetch\(|ModelessShell/, reason: 'owner of state or of a request' },
      { pattern: /GitPanel|ConversationPanel|PalettePanel/, reason: 'a part panel' },
    ])).toEqual([])
  })
})

describe('designer minimap part boundaries', () => {
  it('holds exactly the minimap part and its geometry', () => {
    expect(listDifference(directEntries(srcRoot, MINIMAP), ['DesignerMiniMap.vue', 'minimapGeometry.ts'])).toEqual([])
  })

  it('imports only vue, vue-i18n, its own files and the canvas view, node kind, mapping and graph model contracts', () => {
    expect(importViolations(minimapFiles(), {
      allowed: [
        /^vue$/,
        /^vue-i18n$/,
        /^\.\/[A-Za-z]+(\.vue)?$/,
        /^\.\.\/center\/canvasView$/,
        /^\.\.\/\.\.\/palette\/flowNodeKinds$/,
        /^\.\.\/center\/canvas\/vueFlowMapping$/,
        /^\.\.\/center\/graph\/flowGraph$/,
        // The lines join the sides the canvas joins, through its pure edge anchors.
        /^\.\.\/center\/canvas\/edgeGeometry$/,
      ],
    })).toEqual([])
  })

  it('keeps the geometry free of screens', () => {
    expect(importViolations(minimapFiles().filter((file) => file.path === 'minimapGeometry.ts'), { forbidden: /\.vue$|^vue/ })).toEqual([])
  })

  it('owns no store, request, persistence, vue flow instance, center session or shell', () => {
    const files = minimapFiles()
    expect(importViolations(files, { forbidden: /^pinia$|^axios$|^vue-router$|^@shared\/|@vue-flow|\/shell\/|designerCenterSession|@\/features\// })).toEqual([])
    expect(textViolations(files, [{ pattern: /defineStore|localStorage|sessionStorage|fetch\(|useVueFlow/, reason: 'owner of state, request or vue flow' }])).toEqual([])
  })
})
