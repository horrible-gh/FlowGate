import { describe, expect, it } from 'vitest'
import {
  addedRoutes, baseStyleViolations, centerImportViolations, commandMentionViolations, CONTEXT_MENU_KEY, everyFileOf, headerWidthViolations,
  longerThan, menuConnectorViolations, menuInstallViolations, menuPartViolations, PURE_CENTER_PATH, pureLogicImportViolations,
  shortcutViolations, statementLines, statementViolations, storageWriteViolations, topMenuViolations, typeOnlyImportViolations,
  vueFlowPinViolations,
} from '@testkit/rules/designerRules'
import { fakeTree } from '@testkit/rules/fakeTree'
import { readFolder } from '@testkit/rules/folderRules'
import type { SourceFile } from '@testkit/rules/folderRules'

const file = (text: string, path = 'a.ts'): SourceFile => ({ path, text })
const treeOf = (files: Record<string, string>): string => fakeTree({ src: files }).roots.srcRoot

describe('center judgments on small trees', () => {
  it('names the files that hold the model, the rules and the session of the center, and no screen', () => {
    for (const path of ['graph/flowGraph.ts', 'flowTabs.ts', 'canvasView.ts', 'designerCenterSession.ts', 'layoutSaveQueue.ts']) expect(PURE_CENTER_PATH.test(path), path).toBe(true)
    for (const path of ['DesignerCenter.vue', 'canvas/FlowCanvas.vue', 'flowTabsExtra.ts', 'run/flowRunLock.ts']) expect(PURE_CENTER_PATH.test(path), path).toBe(false)
  })

  it('passes center imports that vue, vue flow in the canvas folder and sibling files may make', () => {
    expect(centerImportViolations([
      file("import a from 'vue'\nimport b from './helper'\n", 'DesignerCenter.vue'),
      file("import f from '@vue-flow/core'\nimport s from '@vue-flow/core/dist/style.css'\nimport up from '../canvasView'\n", 'canvas/FlowCanvas.vue'),
    ])).toEqual([])
  })

  it('names a center file that loads the base style of vue flow although it does not own it, and passes the owner', () => {
    const files = [file("import '@vue-flow/core/dist/style.css'\n", 'canvas/FlowCanvas.vue'), file("import '@vue-flow/core/dist/style.css'\n", 'DesignerCenter.vue')]
    expect(baseStyleViolations(files, ['canvas/FlowCanvas.vue'])).toEqual(['unexpected: DesignerCenter.vue'])
    expect(baseStyleViolations(files, ['canvas/FlowCanvas.vue', 'DesignerCenter.vue'])).toEqual([])
    expect(baseStyleViolations(files.slice(0, 1), ['canvas/FlowCanvas.vue', 'DesignerCenter.vue'])).toEqual(['missing: DesignerCenter.vue'])
  })

  it('names a vue flow version that differs, a second vue flow package and a lock file that disagrees, and passes a pinned tree', () => {
    const pinned = {
      '../package.json': JSON.stringify({ dependencies: { '@vue-flow/core': '1.48.2' } }),
      '../package-lock.json': JSON.stringify({ packages: { '': { dependencies: { '@vue-flow/core': '1.48.2' } }, 'node_modules/@vue-flow/core': { version: '1.48.2' } } }),
    }
    expect(vueFlowPinViolations(treeOf(pinned), '1.48.2')).toEqual([])
    const drifted = {
      '../package.json': JSON.stringify({ dependencies: { '@vue-flow/core': '1.0.0' }, devDependencies: { '@vue-flow/background': '1.0.0' } }),
      '../package-lock.json': JSON.stringify({ packages: { '': { dependencies: { '@vue-flow/core': '1.0.0' } }, 'node_modules/@vue-flow/core': { version: '1.0.0' } } }),
    }
    expect(vueFlowPinViolations(treeOf(drifted), '1.48.2')).toEqual([
      'package.json: @vue-flow/core is 1.0.0, expected 1.48.2',
      'package.json: vue flow packages unexpected: @vue-flow/background',
      'package-lock.json: root entry is not 1.48.2',
      'package-lock.json: installed version is not 1.48.2',
    ])
  })

  it('reads every import statement of a file and names the files that run past a line limit', () => {
    expect(statementLines([file("import a from 'vue'\nconst x = 1\nimport type { B } from './b'\n")])).toEqual([
      { path: 'a.ts', line: "import a from 'vue'" },
      { path: 'a.ts', line: "import type { B } from './b'" },
    ])
    expect(longerThan([file('a\nb\nc\nd'), file('a\nb', 'short.ts')], 3)).toEqual(['a.ts: 4 lines, the limit is 3'])
    expect(longerThan([file('a\nb\nc\nd')], 4)).toEqual([])
  })

  it('names a value import and a transport import where only types may come, and passes type imports', () => {
    expect(typeOnlyImportViolations(file("import { x } from './x'\nimport type { Y } from '@shared/api'\nimport type { Z } from './z'\n"))).toEqual([
      "a.ts: import { x } from './x'",
      "a.ts: import type { Y } from '@shared/api'",
    ])
    expect(typeOnlyImportViolations(file("import type { Z } from './z'\n"))).toEqual([])
  })

  it('names an import of vue, a screen or a far path in pure logic, and passes sibling logic files', () => {
    expect(pureLogicImportViolations(file("import { a } from './a'\nimport { ref } from 'vue'\nimport V from './V.vue'\n"))).toEqual([
      "a.ts: import { ref } from 'vue'",
      "a.ts: import V from './V.vue'",
    ])
    expect(pureLogicImportViolations(file("import { a } from './a'\nimport { b } from '../b'\n"))).toEqual([])
  })

  it('names an import statement that does not match the allowed pattern, and passes the matching ones', () => {
    const allowed = /^import type .* from '\.\/x'$/
    expect(statementViolations(file("import type { A } from './x'\nimport { b } from './x'\n"), allowed)).toEqual(["a.ts: import { b } from './x'"])
    expect(statementViolations(file("import type { A } from './x'\n"), allowed)).toEqual([])
  })
})

describe('context menu judgments on small trees', () => {
  const MENU = 'features/designer/contextMenu'
  const SHELL = 'features/designer/shell/DesignerShell.vue'
  const PALETTE = 'features/designer/palette/PalettePanel.vue'
  const SHELL_IMPORTS = ['../contextMenu/DesignerContextMenu.vue', '../contextMenu/attach/designerMenuConnector']

  it('names a menu file that imports beyond its siblings and two overlay helpers or calls a request, and passes the plain ones', () => {
    const bad = treeOf({ [`${MENU}/Menu.vue`]: "import a from 'vue'\nimport b from '@/core/display/fontScale'\nvoid fetch('x')\n" })
    expect(menuPartViolations(readFolder(bad, MENU, { recursive: false }))).toEqual([
      "Menu.vue: import '@/core/display/fontScale' is not on the allowed list",
      "Menu.vue: uses 'fetch'",
    ])
    const good = treeOf({ [`${MENU}/Menu.vue`]: "import a from 'vue'\nimport b from './Item.vue'\nimport z from '../../../core/overlay/zIndex'\n", [`${MENU}/Item.vue`]: '<template />\n' })
    expect(menuPartViolations(readFolder(good, MENU, { recursive: false }))).toEqual([])
  })

  it('passes a tree where only the shell mounts the menu once and the areas hold the injection key', () => {
    const srcRoot = treeOf({
      [`${MENU}/DesignerContextMenu.vue`]: '<template />\n',
      [SHELL]: "import M from '../contextMenu/DesignerContextMenu.vue'\nimport C from '../contextMenu/attach/designerMenuConnector'\n<DesignerContextMenu />\n",
      [PALETTE]: `inject(${CONTEXT_MENU_KEY})\n`,
      'features/designer/center/Other.vue': 'const a = 1\n',
    })
    expect(menuInstallViolations(srcRoot, MENU, SHELL, SHELL_IMPORTS, [PALETTE])).toEqual([])
  })

  it('names an area that imports or mounts the menu, a guard call, a second mount and a file that holds the key without the right', () => {
    const srcRoot = treeOf({
      [SHELL]: "import M from '../contextMenu/DesignerContextMenu.vue'\n<DesignerContextMenu />\n<DesignerContextMenu />\n",
      [PALETTE]: `import h from '../contextMenu/host'\n<DesignerContextMenu />\nattachRightButtonGuard(x)\nconst k = ${CONTEXT_MENU_KEY}\n`,
      'features/designer/center/Other.vue': `const k = ${CONTEXT_MENU_KEY}\n`,
    })
    expect(menuInstallViolations(srcRoot, MENU, SHELL, SHELL_IMPORTS, [PALETTE])).toEqual([
      `${PALETTE}: imports '../contextMenu/host'`,
      `${PALETTE}: mounts the menu view`,
      `${PALETTE}: calls the right button guard`,
      `${SHELL}: import missing: ../contextMenu/attach/designerMenuConnector`,
      `${SHELL}: the menu view must be mounted exactly once`,
      'injecting files unexpected: features/designer/center/Other.vue',
    ])
  })

  it('lets the one reader file import exactly its listed modules, and still names every other file and any other module', () => {
    const READER = 'app/mobile/useMobileTreeMenu.ts'
    const reader = { path: READER, imports: [`@/${MENU}/projectTreeMenu`, `@/${MENU}/attach/Windows.vue`] }
    const shell = "import M from '../contextMenu/DesignerContextMenu.vue'\nimport C from '../contextMenu/attach/designerMenuConnector'\n<DesignerContextMenu />\n"
    const listed = `import { a } from '@/${MENU}/projectTreeMenu'\nconst w = () => import('@/${MENU}/attach/Windows.vue')\n`
    const violations = (files: Record<string, string>) => menuInstallViolations(treeOf({ [SHELL]: shell, ...files }), MENU, SHELL, SHELL_IMPORTS, [], reader)
    expect(violations({ [READER]: listed })).toEqual([])
    expect(violations({ [READER]: `${listed}const c = () => import('@/${MENU}/attach/designerMenuConnector')\nconst v = '<DesignerContextMenu />'\n` })).toEqual([
      `${READER}: import unexpected: @/${MENU}/attach/designerMenuConnector`,
      `${READER}: mounts the menu view`,
    ])
    expect(violations({ [READER]: listed, 'app/mobile/screens/Other.vue': `const w = () => import('@/${MENU}/attach/Windows.vue')\n` })).toEqual([
      `app/mobile/screens/Other.vue: imports '@/${MENU}/attach/Windows.vue'`,
    ])
  })

  it('names a connector file beyond the list, an import beyond the allowed ones and a request or project path, and passes a clean folder', () => {
    const bad = [file("import x from '@/features/project/cardIds'\nvoid fetch('x')\n", 'a.ts'), file('', 'extra.ts')]
    expect(menuConnectorViolations(bad, ['a.ts'])).toEqual([
      'connector files unexpected: extra.ts',
      "a.ts: import '@/features/project/cardIds' is not on the allowed list",
      "a.ts: uses '@/features/project'",
      "a.ts: uses 'fetch'",
    ])
    const good = [
      file("import a from 'vue'\nimport b from './menuActions'\nimport c from '../../center/designerCenterSession'\n", 'designerMenuConnector.ts'),
      file('', 'menuActions.ts'),
    ]
    expect(menuConnectorViolations(good, ['designerMenuConnector.ts', 'menuActions.ts'])).toEqual([])
  })

  it('reads the routes added after a marker, in order, and leaves out the routes before it and other calls', () => {
    const text = [
      'putRequest(`/before`)',
      '// ── marker',
      'patchRequest<void>(`/x/${id}`, {})',
      'getRequest(`/ignored`)',
      'api.delete(`/y`)',
      'postFormRequest(`/z`)',
    ].join('\n')
    expect(addedRoutes(text, '// ── marker')).toEqual(['patchRequest /x/${id}', 'api.delete /y', 'postFormRequest /z'])
    expect(addedRoutes(text.replace('api.delete(`/y`)', ''), '// ── marker')).toEqual(['patchRequest /x/${id}', 'postFormRequest /z'])
  })

  it('names a command that the files mention although it is not connected, and passes files without it', () => {
    expect(commandMentionViolations([file("case 'file.open': run()")], ['file.open', 'file.rename'])).toEqual(["a.ts: mentions 'file.open'"])
    expect(commandMentionViolations([file("const x = 'file.other'")], ['file.open', 'file.rename'])).toEqual([])
  })

  it('reads the ts and vue files directly in a folder and leaves out other kinds and nested folders', () => {
    const srcRoot = treeOf({ 'a/x.ts': '1', 'a/y.vue': '2', 'a/z.css': '3', 'a/sub/w.ts': '4' })
    expect(everyFileOf(srcRoot, 'a')).toEqual([{ path: 'x.ts', text: '1' }, { path: 'y.vue', text: '2' }])
  })
})

describe('top band judgments on small sources', () => {
  const MENUS = ['file', 'edit', 'run', 'view', 'window', 'help'].map((key) => ({ key, entries: [{ kind: 'command', command: `${key}.go` }] }))
  const SELECT_TOOLS = ['select_mode', 'select_mode_off', 'select_mode_on'].map((name) => `{{ t('gui.designer.top.tools.${name}') }}`).join('\n')

  it('passes a storage write of the expected key from the header', () => {
    expect(storageWriteViolations([file("localStorage.setItem('k', v)", 'h.ts')], 'h.ts', ["setItem('k', v)"])).toEqual([])
    expect(storageWriteViolations([file("localStorage.setItem('k', v)", 'h.ts')], 'h.ts', [])).toEqual(["h.ts: storage write unexpected: setItem('k', v)"])
    expect(storageWriteViolations([file("localStorage.setItem('k', v)", 'h.ts')], 'h.ts', ["setItem('k', v)", "removeItem('k')"])).toEqual(["h.ts: storage write missing: removeItem('k')"])
  })

  it('names a keyboard event and a shortcut word in a top file, and passes a file without them', () => {
    expect(shortcutViolations([file('const label = "Press F5"')])).toEqual(['a.ts: /Ctrl|F5|Shift\\+/'])
    expect(shortcutViolations([file('const label = "Run"')])).toEqual([])
  })

  it('passes a menu bar with its six menus and a toolbar of edit, view and validate commands only', () => {
    const toolbar = `<button data-command="edit.undo">x</button><button data-command="run.validate">y</button>\n${SELECT_TOOLS}\n`
    expect(topMenuViolations({ DESIGNER_MENUS: MENUS }, toolbar)).toEqual([])
  })

  it('names a missing menu, a node tool, a connect tool, a stray select tool and a toolbar command beyond edit, view and validate', () => {
    const toolbar = `<button data-command="file.open">x</button>\n${SELECT_TOOLS}\n{{ t('gui.designer.top.tools.add_node') }} {{ t('gui.designer.top.tools.connect_edge') }} {{ t('gui.designer.top.tools.select_all') }}\n`
    expect(topMenuViolations({ DESIGNER_MENUS: MENUS.slice(0, 5) }, toolbar)).toEqual([
      'menus missing: help',
      'toolbar tool add_node',
      'toolbar tool connect_edge',
      'select tools unexpected: select_all',
      'toolbar has a command outside edit, view and validate',
    ])
  })

  it('passes a header with content-width side groups, clipped labels and two labels', () => {
    const header = [
      '<span class="designer-header-label">a</span><span class="designer-header-label">b</span>',
      'grid-template-columns: minmax(max-content, 1fr) minmax(220px, 680px) minmax(max-content, 1fr);',
      '@media (max-width: 1199px) { .designer-header-label { position: absolute; clip: rect(0 0 0 0); } }',
    ].join('\n')
    expect(headerWidthViolations(header)).toEqual([])
    expect(headerWidthViolations(header.replace('<span class="designer-header-label">b</span>', ''))).toEqual(['the header has 1 labels, expected 2'])
  })
})
