import { describe, expect, it } from 'vitest'
import {
  checkFileKinds,
  checkMirror,
  checkNames,
  checkSplitLeftovers,
  checkTopFolders,
  describeViolations,
} from '@testkit/rules/testTreeRules'
import { fakeTree } from '@testkit/rules/fakeTree'

const paths = (violations: { path: string }[]) => violations.map((item) => item.path).sort()

describe('T1 top-folder', () => {
  it('flags a folder and a file directly under tests', () => {
    const { roots } = fakeTree({ tests: ['helpers/a.ts', 'areas.json', 'shared/a.spec.ts'] })
    expect(paths(checkTopFolders(roots))).toEqual(['areas.json', 'helpers'])
  })

  it('accepts the nine allowed folders and ignores empty and hidden folders', () => {
    const { roots } = fakeTree({
      tests: [
        'app/a.spec.ts', 'components/a.spec.ts', 'core/a.spec.ts', 'features/a.spec.ts', 'login/a.spec.ts',
        'shared/a.spec.ts', 'architecture/a.spec.ts', 'testkit/a.ts', 'setup/a.ts', 'misc/', '.cache/x.json',
      ],
    })
    expect(checkTopFolders(roots)).toEqual([])
  })
})

describe('T2 mirror', () => {
  it('flags a folder with no source folder and a folder inside a split folder', () => {
    const { roots } = fakeTree({
      src: ['features/foo/Bar.vue'],
      tests: ['features/misc/a.spec.ts', 'features/foo/Bar/inner/a.spec.ts', 'features/foo/Bar/a.spec.ts'],
    })
    expect(paths(checkMirror(roots))).toEqual(['features/foo/Bar/inner', 'features/misc'])
  })

  it('accepts folders that follow the source and a split folder named like a source file', () => {
    const { roots } = fakeTree({
      src: ['features/foo/Bar.vue', 'features/foo/util.ts'],
      tests: ['features/foo/Bar/a.spec.ts', 'features/foo/util/a.spec.ts', 'features/foo/c.spec.ts'],
    })
    expect(checkMirror(roots)).toEqual([])
  })
})

describe('T3 file-kind', () => {
  it('flags a non-spec file in a spec folder and a spec in testkit or setup', () => {
    const { roots } = fakeTree({
      tests: ['shared/data.json', 'architecture/note.md', 'testkit/seed/x.spec.ts', 'setup/y.test.ts', 'shared/ok.spec.ts'],
    })
    expect(paths(checkFileKinds(roots))).toEqual(['architecture/note.md', 'setup/y.test.ts', 'shared/data.json', 'testkit/seed/x.spec.ts'])
  })

  it('accepts specs in spec folders and plain files in testkit and setup', () => {
    const { roots } = fakeTree({
      tests: ['features/a.spec.ts', 'architecture/z.spec.ts', 'testkit/x.ts', 'testkit/README.md', 'setup/y.ts'],
    })
    expect(checkFileKinds(roots)).toEqual([])
  })
})

describe('T4 name', () => {
  it('flags wrong forms and number or part tags in file names', () => {
    const { roots } = fakeTree({
      tests: [
        'shared/Foo-Bar.spec.ts', 'shared/1foo.spec.ts', 'shared/foo_bar.spec.ts', 'shared/attach.part.spec.ts',
        'shared/attach0030.spec.ts', 'shared/cardF135.spec.ts', 'shared/uploadPart2.spec.ts', 'shared/v02Window.spec.ts',
      ],
    })
    expect(paths(checkNames(roots))).toEqual([
      'shared/1foo.spec.ts', 'shared/Foo-Bar.spec.ts', 'shared/attach.part.spec.ts', 'shared/attach0030.spec.ts',
      'shared/cardF135.spec.ts', 'shared/foo_bar.spec.ts', 'shared/uploadPart2.spec.ts', 'shared/v02Window.spec.ts',
    ])
  })

  it('accepts camelCase and component names, including letters mixed with digits', () => {
    const { roots } = fakeTree({
      tests: [
        'shared/Parts.spec.ts', 'shared/Partial.spec.ts', 'shared/i18n.spec.ts', 'shared/base64.spec.ts',
        'shared/FlowAttachmentWindow.spec.ts', 'shared/deleteQueue.spec.ts',
      ],
    })
    expect(describeViolations(checkNames(roots))).toEqual([])
  })

  it('flags the name of a split folder', () => {
    const { roots } = fakeTree({ tests: ['shared/misc_x/a.spec.ts', 'shared/part2/a.spec.ts'] })
    expect(paths(checkNames(roots))).toEqual(['shared/misc_x', 'shared/part2'])
  })
})

describe('T5 split-leftover', () => {
  it('flags the original spec that sits next to its split folder', () => {
    const { roots } = fakeTree({
      src: ['shared/api.ts'],
      tests: ['shared/api.spec.ts', 'shared/api/errors.spec.ts'],
    })
    expect(paths(checkSplitLeftovers(roots))).toEqual(['shared/api.spec.ts'])
  })

  it('accepts a split folder without its original, and an original without a folder', () => {
    const { roots } = fakeTree({
      src: ['shared/api.ts', 'shared/auth.ts'],
      tests: ['shared/api/errors.spec.ts', 'shared/auth.spec.ts'],
    })
    expect(checkSplitLeftovers(roots)).toEqual([])
  })
})
