import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// No browser-native confirm / alert / prompt in src: use components/ui/ConfirmDialog.vue.
const SRC = resolve(__dirname, '../../src')
const NAMES = 'confirm|alert|prompt'
const ON_WINDOW = new RegExp(`\\b(?:window|globalThis|self)\\s*\\??\\.\\s*(?:${NAMES})\\b`, 'g')
const BARE_CALL = new RegExp(`(?<![\\w$.])(${NAMES})\\s*\\(`, 'g')
const METHOD_DECLARATION = new RegExp(`^\\s*(?:async\\s+)?(?:${NAMES})\\s*\\(.*\\)\\s*[:{]`)
const IN_COMMENT = /(^|[^:])\/\/|\/\*|<!--|^\s*\*/

function filesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    return statSync(full).isDirectory() ? filesUnder(full) : [full]
  })
}

// A bare `confirm(` is fine when the file declares or destructures its own `confirm`.
function declaresLocal(src: string, name: string): boolean {
  return new RegExp(`\\bfunction\\s+${name}\\b|\\b(?:const|let|var)\\s+${name}\\b|[{,]\\s*${name}\\s*[,}]`).test(src)
}

function nativeDialogUses(src: string): string[] {
  const hits: string[] = []
  src.split('\n').forEach((line, i) => {
    const found = [...line.matchAll(ON_WINDOW)].map((m) => m.index).concat(
      [...line.matchAll(BARE_CALL)]
        .filter((m) => !declaresLocal(src, m[1]) && !METHOD_DECLARATION.test(line))
        .map((m) => m.index),
    )
    if (found.some((at) => !IN_COMMENT.test(line.slice(0, at)))) hits.push(`${i + 1}  ${line.trim()}`)
  })
  return hits
}

describe('no browser-native dialogs in src (v02test.0171)', () => {
  it('the detector catches native dialog uses', () => {
    for (const code of [
      "if (window.confirm('x')) go()",
      "window.alert('x')",
      "const name = window.prompt('x')",
      "globalThis.confirm('x')",
      'const ask = window.confirm',
      "if (confirm('x')) go()",
      "alert('x')",
      '<button @click="confirm(\'x\')">x</button>',
    ]) {
      expect(nativeDialogUses(code), code).toHaveLength(1)
    }
    expect(nativeDialogUses("const a = 1\n\nwindow.confirm('x')")).toEqual(["3  window.confirm('x')"])
  })

  it('the detector leaves same-named members, declarations, locals and comments alone', () => {
    for (const code of [
      "session.confirm('x')",
      "ctx.confirm({ title: 'x' })",
      'openConfirm()',
      'async function confirm(): Promise<void> {}',
      '  confirm(request: GitConfirmRequest, stillValid?: () => boolean): void',
      '  confirm(): Promise<void>',
      "const { worktree, confirm } = useGitWorktree()\nconfirm({ title: 'x' })",
      '// the confirm() service layer',
      ' * a confirm (the large badge)',
      '<!-- triangle-alert (alert) -->',
      "const ops = ['confirm']",
      '<div role="alert" @confirm="onConfirm" />',
    ]) {
      expect(nativeDialogUses(code), code).toEqual([])
    }
  })

  it('src has none', () => {
    const files = filesUnder(SRC).filter((f) => /\.(ts|vue)$/.test(f))
    const rel = (file: string) => relative(SRC, file).replace(/\\/g, '/')
    expect(files.map(rel)).toContain('app/App.vue')
    const hits = files.flatMap((file) => nativeDialogUses(readFileSync(file, 'utf8')).map((hit) => `${rel(file)}:${hit}`))
    expect(hits).toEqual([])
  })
})
