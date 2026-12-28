// Public surface of features/git: the Designer right Tool Panel `Git` tab
// part a Tool Panel Container mounts —
// `<DesignerGitPanel :project-id :flow :active :read-only :refresh-token @badge-change @open-diff
//   @open-confirm-settings @windows-change @station />` — plus the data boundary a container or test may
// replace and the shapes of the part's events. Cards, windows, the session and the API adapter
// stay internal. the earlier change adds the Group worktree boundary type (GitWorktreeSource) and
// the worktree / group values of the `open-diff` intent (GitFileOrigin, GitDiffIntent). Its the earlier implementation
// adds the Designer Center Diff the Shell owns: the session factory, its screen and their types
// (0066 D#2 §2-3), and the `git-center-diff-refresh` request shape.
// takes the Center Diff back inside the part — it is the Git modeless `Diff`
// tab detail the panel owns — so neither it nor `git-center-diff-refresh` is public any more; the
// worktree intents of `open-diff` no longer go up (the 0033 ones do, unchanged).
export { default as DesignerGitPanel } from './DesignerGitPanel.vue'
// The Git station: the part itself (the workspace's Git tab, a phone's screen) and its small window.
export { default as GitStation } from './GitStation.vue'
export { default as GitStationWindow } from './GitStationWindow.vue'
// `Git settings`: a button with the connection window behind it, for the project's Git settings and the Git station.
export { default as GitSettingsButton } from './GitSettingsButton.vue'
export type { StationPick } from './stationGraph'
export type { GitSource, GitWorktreeSource } from './gitSource'
export type {
  GitApplyRequest,
  GitBadge,
  GitConfirmSettingsIntent,
  GitConnectBusy,
  GitConnectForm,
  GitConnectInitial,
  GitConnectMessage,
  GitConnectProvider,
  GitConnectTestState,
  GitDiffIntent,
  GitFileLetter,
  GitFileOrigin,
  GitWindowDescriptor,
  GitWindowKind,
} from './types'
