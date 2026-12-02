import { readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

// The Git panel styles are split over several gitPanel*.css files. Read them in the order
// DesignerGitPanel.vue imports them, so rule lookups see the whole stylesheet as the page does.
const GIT = join(resolve(__dirname, '../../..'), 'src/features/git')

export function gitPanelCss(): string {
  const panel = readFileSync(join(GIT, 'DesignerGitPanel.vue'), 'utf8')
  const names = [...panel.matchAll(/^import '\.\/(gitPanel\w*\.css)'$/gm)].map((match) => match[1])
  if (!names.length) throw new Error('DesignerGitPanel.vue imports no gitPanel*.css')
  return names.map((name) => readFileSync(join(GIT, name), 'utf8')).join('\n')
}
