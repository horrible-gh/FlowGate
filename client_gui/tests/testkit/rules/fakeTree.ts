import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { onTestFinished } from 'vitest'
import type { TreeRoots } from '@testkit/rules/sourceFiles'

/** Files as a list of paths (empty content) or as path -> content. A path ending in `/` makes an empty folder. */
export type FileSet = string[] | Record<string, string>

export interface FakeTree {
  roots: TreeRoots
  /** Add files after the tree was made. */
  add: (area: 'src' | 'tests', files: FileSet) => void
}

/** A small tests/ and src/ tree in a temporary folder, removed when the test ends. Call it inside a test. */
export function fakeTree(layout: { src?: FileSet; tests?: FileSet } = {}): FakeTree {
  const root = mkdtempSync(join(tmpdir(), 'fg-tree-'))
  const roots: TreeRoots = { testsRoot: join(root, 'tests'), srcRoot: join(root, 'src') }
  mkdirSync(roots.testsRoot, { recursive: true })
  mkdirSync(roots.srcRoot, { recursive: true })
  onTestFinished(() => rmSync(root, { recursive: true, force: true }))

  const add = (area: 'src' | 'tests', files: FileSet) => {
    const base = area === 'src' ? roots.srcRoot : roots.testsRoot
    const entries = Array.isArray(files) ? files.map((path): [string, string] => [path, '']) : Object.entries(files)
    for (const [path, content] of entries) {
      if (path.endsWith('/')) {
        mkdirSync(join(base, path), { recursive: true })
        continue
      }
      mkdirSync(dirname(join(base, path)), { recursive: true })
      writeFileSync(join(base, path), content, 'utf8')
    }
  }
  add('src', layout.src ?? [])
  add('tests', layout.tests ?? [])
  return { roots, add }
}
