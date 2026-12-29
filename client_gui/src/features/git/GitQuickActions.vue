<template>
  <div class="gq" data-test="git-quick-actions">
    <!-- What the run says is on top, what can be pressed is below it. -->
    <section class="one" :class="{ off: !!lockText && !plan }">
      <div class="gq-info">
        <template v-if="plan && active">
          <!-- A stopped run folds beside a different conflict session. Both views share the close action.
               The server provides no timestamp for the run, so the summary omits the date. -->
          <div v-if="folded" class="bar gq-past" role="status" data-test="git-execution-folded">
            <button ref="unfoldButton" type="button" class="ib sm gh2" data-test="git-execution-fold" aria-expanded="false" :title="words.runUnfold" :aria-label="words.runUnfold" @click="setUnfolded(true)"><GitIcon name="next" :size="13" /></button>
            <span class="why" data-test="git-folded-reason" :title="foldedText">{{ foldedText }}</span>
            <button type="button" class="ib sm gh2" data-test="git-cancel" :title="words.cancelRun" :aria-label="words.cancelRun" @click="wt.clearExecution()"><GitIcon name="x" :size="13" /></button>
          </div>
          <div v-else class="chain" data-test="git-execution-steps">
            <button v-if="foldable" ref="foldButton" type="button" class="ib sm gh2" data-test="git-execution-fold" aria-expanded="true" :title="words.runFold" :aria-label="words.runFold" @click="setUnfolded(false)"><GitIcon name="down" :size="13" /></button>
            <template v-for="(step, index) in plan.steps" :key="index">
              <i v-if="index" class="ar" aria-hidden="true" />
              <span class="st" :class="stepClass(index)" :title="step === 'update' ? skipTitle : undefined"><span v-if="stepClass(index) === 'now'" class="spin"><GitIcon name="spin" :size="12" /></span><GitIcon v-else-if="stepClass(index) === 'done'" name="ok" :size="12" /><GitIcon v-else-if="paused && stepClass(index) === 'bad'" name="x" :size="12" />{{ words[step] }}</span>
            </template>
          </div>
          <div v-if="paused && !folded" class="gq-stop" role="status" data-test="git-execution-result">
            <div class="gq-reason" data-test="git-stop-reason" :title="stopTitle">{{ stopText }}</div>
          </div>
          <!-- the server run waits on a conflict session (Fetch or merge). Say so instead of
               「멈춤」, and host the conflict card right here: the run goes on by itself once the session is resolved. -->
          <div v-else-if="waiting" class="bar" role="status" data-test="git-execution-waiting" :data-ai="plan.conflictAi?.state ?? undefined">
            <span v-if="plan.conflictAi?.state === 'running'" class="spin"><GitIcon name="spin" :size="13" /></span>
            <span class="why" :title="waitTitle">{{ waitText }}</span>
          </div>
          <div v-if="rb && paused && !folded" class="gq-rb" role="group" data-test="git-rollback" :data-phase="rb.phase">
            <template v-if="rb.phase === 'loading'"><span class="spin"><GitIcon name="spin" :size="12" /></span> {{ words.rbLoading }}</template>
            <template v-else-if="rb.phase === 'done'">
              <b data-test="git-rollback-done">{{ words.rbDone.replace('{target}', rb.target) }}</b>
              <span data-test="git-rollback-next">{{ words.rbNext }}</span>
            </template>
            <template v-else-if="rb.phase === 'failed' || !rb.view">
              <b data-test="git-rollback-failed">{{ words.rbFailed }} · {{ rb.why }}</b>
              <button type="button" class="tb gq-ghost" @click="rb = null">{{ words.close }}</button>
            </template>
            <template v-else>
              <b>{{ words.rbTitle.replace(/\{target\}/g, rb.target) }}</b>
              <div class="rbh">{{ words.rbRemoved }}</div>
              <div v-if="rb.view.commitsTruncated" class="rbwarn" role="alert" data-test="git-rollback-truncated">{{ rollbackTruncatedText }}</div>
              <ul data-test="git-rollback-commits">
                <li v-for="c in rb.view.commits" :key="c.sha"><code>{{ c.sha.slice(0, 7) }}</code> {{ c.subject }}<template v-if="c.merge"> · {{ c.groupId ?? '' }}<template v-if="c.commitCount != null"> · {{ words.rbCommits.replace('{n}', String(c.commitCount)) }}</template></template></li>
              </ul>
              <div class="rbh">{{ words.rbKept }}</div>
              <div data-test="git-rollback-kept">{{ words.rbKeptText }}</div>
              <template v-if="rb.view.otherFlows.length">
                <div class="rbh">{{ words.rbOthers }}</div>
                <ul data-test="git-rollback-others"><li v-for="f in rb.view.otherFlows" :key="f.groupId">{{ f.groupId }} · {{ words.rbCommits.replace('{n}', String(f.commitCount)) }}</li></ul>
              </template>
              <div class="bar">
                <button type="button" class="tb gq-danger" data-test="git-rollback-confirm" :disabled="rb.phase === 'busy'" @click="runRollback">{{ words.rbConfirm }}</button>
                <button type="button" class="tb gq-ghost" :disabled="rb.phase === 'busy'" @click="rb = null">{{ words.close }}</button>
              </div>
            </template>
          </div>
          <template v-if="hostsCard">
            <GitConflictCard v-if="session.groupCard.value === 'conflict' || session.groupCard.value === 'unsupported'" :unsupported="session.groupCard.value === 'unsupported'" />
            <GitAiResolvingCard v-else-if="session.groupCard.value === 'ai'" />
            <GitReviewCard v-else-if="session.groupCard.value === 'review'" />
          </template>
        </template>
        <template v-else-if="lockText">
          <div class="ad" role="status" data-test="git-lock-reason">{{ lockText }}</div>
          <!-- an open Git session no card shows still blocks every action — say which one and give
               the way out here (abort it) instead of a bare code. The Git station is the footer icon and reading again is
               the header's refresh, so neither is repeated on this line. -->
          <template v-if="openSession">
            <div class="bar gq-session" data-test="git-open-session" :data-session-kind="openSession.sessionKind ?? undefined">
              <span class="why">{{ words.sessionHint }}</span>
              <span v-if="sessionBusy" class="spin"><GitIcon name="spin" :size="13" /></span>
              <button v-else-if="openSession.mergeId !== null" type="button" class="gq-link" :class="{ 'gq-danger': abortAsk }" data-test="git-session-abort" :disabled="session.state.mergeReadOnly" @click="abortSession">{{ abortAsk ? words.sessionAbortSure : words.sessionAbort }}</button>
            </div>
            <div v-if="abortRefused" class="gq-refused" role="alert" data-test="git-session-refused">{{ abortRefused }}</div>
          </template>
        </template>
        <template v-else>
          <div class="chain" data-test="git-execution-steps">
            <template v-for="(step, index) in idleSteps" :key="step">
              <i v-if="index" class="ar" aria-hidden="true" />
              <span v-if="settled.includes(step)" class="st done"><GitIcon name="ok" :size="12" />{{ words[step] }}</span>
              <span v-else-if="step === 'commit'" class="st" :class="{ skip: !selectedCount }"><span>{{ words.files }} <template v-if="wt.state.status?.counts.changed !== 0"><b>{{ selectedCount }}</b>/</template><span data-test="git-worktree-summary-changed">{{ wt.state.status?.counts.changed ?? '—' }}</span></span></span>
              <span v-else-if="step === 'update'" class="st" :class="{ skip: !behind }" :title="skipTitle"><span>{{ words.update }}<template v-if="behind">{{ ' ' }}<b>{{ behind }}</b></template></span></span>
              <span v-else-if="step === 'merge'" class="st" :class="{ skip: !mergeTodo }" :title="summaryMergeTip"><span>{{ wt.state.mergeTarget ?? '—' }}<template v-if="!emptyMerges && ahead !== 0">{{ ' ' }}<b data-test="git-summary-merge-ahead">{{ summaryAhead ?? '—' }}</b></template></span></span>
              <span v-else class="st" :class="{ skip: !pushTodo }"><span>origin<template v-if="unpushed > 0">{{ ' ' }}<b data-test="git-summary-push-ahead">{{ unpushed }}</b></template></span></span>
            </template>
          </div>
          <!-- The done marks say that a run is complete; a line is left only for what they do not say. -->
          <div v-if="plan && ended && (plan.status === 'remaining' || plan.skipped?.update)" class="res left" role="status" data-test="git-execution-result" :title="skipTitle">{{ resultTitle }}</div>
        </template>
      </div>

      <div v-if="!paused" class="gq-act">
        <template v-if="!active && !lockText && files.length">
          <div class="bar">
            <button type="button" class="tb gq-ghost" data-test="git-files-toggle" :aria-expanded="filesOpen" @click="filesOpen = !filesOpen">{{ words.pickFiles }}<GitIcon name="down" :size="12" /></button>
            <component :is="wt.state.suggestion?.styled ? 'textarea' : 'input'" class="inp" data-test="git-message" :value="wt.state.message" :disabled="busy" :placeholder="words.message" :aria-label="words.message" @input="typeWorktreeMessage(wt, $event)" @compositionend="typeWorktreeMessage(wt, $event)" />
          </div>
          <template v-if="filesOpen">
            <div v-if="files.length > 8" class="bar"><input v-model="search" class="inp" data-test="git-file-search" :placeholder="words.search" :aria-label="words.search" /><span class="cnt">{{ filteredFiles.length }}/{{ files.length }}</span></div>
            <label class="li gq-all"><input type="checkbox" :checked="selectedCount === files.length" :disabled="busy" @change="toggleAll" /><span class="t">{{ words.all }}</span><span class="r">{{ selectedCount }}/{{ files.length }}</span></label>
            <div class="list" data-test="git-file-list">
              <label v-for="file in filteredFiles" :key="file.path" class="li" :title="file.path">
                <input type="checkbox" :checked="!excluded.includes(file.path)" :disabled="busy" @change="toggle(file.path)" />
                <span class="fl" :class="'l' + letter(file)">{{ letter(file) }}</span><span class="t">{{ file.path }}</span>
              </label>
            </div>
          </template>
        </template>
        <div class="bar">
          <div v-if="!running" class="mseg" role="group" :aria-label="words.scope" data-test="git-scopes">
            <button v-for="item in scopes" :key="item" type="button" :class="{ on: scope === item }" :disabled="busy || waiting" :aria-pressed="scope === item" @click="scope = item">{{ words[item + 'Scope'] }}</button>
          </div>
          <button type="button" class="big" data-test="git-execute" :disabled="disabled || running || executeNeedsMerge" @click="execute(false)">{{ running || (busy && plan) ? words.running : words.execute }}</button>
        </div>
      </div>
      <div v-else-if="plan && !folded" class="gq-act" data-test="git-stop-actions">
        <div class="bar">
          <button type="button" class="ib" data-test="git-cancel" :title="words.close" :aria-label="words.close" @click="wt.clearExecution()"><GitIcon name="x" :size="14" /></button>
          <button v-if="filesIcon" type="button" class="ib" data-test="git-fix-files" :title="words.fix_files" :aria-label="words.fix_files" @click="runFix('files')"><GitIcon name="file" :size="14" /></button>
          <button v-if="rejectLines.length" type="button" class="ib" data-test="git-reject-open" aria-haspopup="dialog" :title="words.errorOpen" :aria-label="words.errorOpen" @click="errorOpen = true"><GitIcon name="detail" :size="14" /></button>
          <button v-if="sameReject && rb?.phase !== 'done'" type="button" class="ib" data-test="git-reject-rollback" :title="words.rbOpen" :aria-label="words.rbOpen" :disabled="disabled || session.state.mergeReadOnly || rb?.phase === 'loading' || rb?.phase === 'busy'" @click="openRollback"><GitIcon name="undo" :size="14" /></button>
          <div class="gq-right">
            <button v-for="fix in textFixes" :key="fix" type="button" class="tb gq-ghost" :data-test="'git-fix-' + fix" @click="runFix(fix)">{{ words['fix_' + fix] }}</button>
            <button v-if="(plan.error !== 'merge_conflict' || !conflict) && rb?.phase !== 'done'" type="button" class="tb" :class="sameReject || plan.error === 'uncommitted_changes' ? 'gq-ghost' : 'gq-main'" data-test="git-retry" :disabled="disabled" @click="execute(true)">{{ retryLabel }}</button>
            <button v-if="plan.error === 'uncommitted_changes'" type="button" class="tb gq-main" data-test="git-commit-continue" :disabled="disabled" @click="commitRemaining">{{ words.commitContinue }}</button>
          </div>
        </div>
      </div>
    </section>

    <!-- The panel's row of icons: its first one opens the individual actions right below it. -->
    <slot name="footer" :open="each" :label="words.individual" :toggle="() => { each = !each }" />
    <div v-show="each" class="acts" data-test="git-individual-rows">
      <div class="act" :class="{ off: !commitOn && open !== 'commit' }">
        <div class="atop">
          <span class="aico"><GitIcon name="commit" :size="16" /></span><b>{{ words.commit }}</b>
          <span class="ad"><template v-if="rowLock">{{ rowLock }}</template><template v-else-if="dirty">{{ words.changedFiles }} <em>{{ dirty }}</em></template><template v-else>{{ words.noCommit }}</template></span>
          <span v-if="wt.state.busy === 'commit'" class="spin"><GitIcon name="spin" /></span>
          <button v-else type="button" class="ib" :class="{ pri: open === 'commit' }" data-test="git-open-commit" :disabled="!commitOn" :title="words.commit" :aria-label="words.commit" @click="toggleOpen('commit')"><GitIcon name="commit" /></button>
        </div>
        <div v-if="open === 'commit' && commitOn" class="sub">
          <div v-if="files.length > 8" class="bar"><input v-model="search" class="inp" :placeholder="words.search" :aria-label="words.search" /><span class="cnt">{{ filteredFiles.length }}/{{ files.length }}</span></div>
          <label class="li gq-all"><input type="checkbox" :checked="selectedCount === files.length" @change="toggleAll" /><span class="t">{{ words.all }}</span><span class="r">{{ selectedCount }}/{{ files.length }}</span></label>
          <div class="list">
            <label v-for="file in filteredFiles" :key="file.path" class="li" :title="file.path">
              <input type="checkbox" :checked="!excluded.includes(file.path)" @change="toggle(file.path)" />
              <span class="fl" :class="'l' + letter(file)">{{ letter(file) }}</span><span class="t">{{ file.path }}</span>
              <button type="button" class="gq-diff" data-test="git-worktree-entry" data-tab="files" :title="words.fileDetails" :aria-label="words.fileDetails" @click.prevent="emit('details', 'files')"><GitIcon name="diff" :size="12" /></button>
            </label>
          </div>
          <div class="bar">
            <component :is="wt.state.suggestion?.styled ? 'textarea' : 'input'" class="inp" :value="wt.state.message" :placeholder="words.commitMessage" :aria-label="words.commitMessage" @input="typeWorktreeMessage(wt, $event)" @compositionend="typeWorktreeMessage(wt, $event)" />
            <button type="button" class="ib pri" data-test="git-action-commit" :disabled="disabled || !selectedCount || !wt.state.message.trim()" :title="words.commit" :aria-label="words.commit" @click="commitNow"><GitIcon name="ok" /></button>
          </div>
        </div>
      </div>

      <div class="act" :class="{ off: !updateOn || behind === 0 }">
        <div class="atop">
          <span class="aico"><GitIcon name="fetch" :size="16" /></span><b>{{ words.update }}</b>
          <span class="ad"><template v-if="rowLock">{{ rowLock }}</template><template v-else-if="behind !== 0">{{ words.baseChanged }} <em>{{ behind ?? '—' }}</em><template v-if="dirty"> · <i>{{ words.commitFirst }}</i></template></template><template v-else>{{ words.noFetch }}</template></span>
          <span v-if="wt.state.busy === 'update'" class="spin"><GitIcon name="spin" /></span>
          <button v-else type="button" class="ib" data-test="git-action-update" :disabled="!updateOn" :title="words.update" :aria-label="words.update" @click="wt.updateFromBase()"><GitIcon name="fetch" /></button>
        </div>
      </div>

      <div class="act" :class="{ off: !mergeOn && open !== 'merge' }">
        <div class="atop">
          <span class="aico"><GitIcon name="merge" :size="16" /></span><b>{{ words.merge }}</b>
          <span class="ad"><template v-if="rowLock">{{ rowLock }}</template><template v-else-if="mergeRefusedText"><span data-test="git-merge-refused">{{ mergeRefusedText }}</span></template><template v-else-if="emptyMerges"><span data-test="git-worktree-summary-merge" hidden>0</span><span :title="mergeTip">{{ words.noMergeChange }}</span></template><template v-else-if="ahead !== 0"><span :title="mergeTip"><template v-if="aheadCommits !== 0 || !aheadMerges">{{ words.commits }} <em data-test="git-worktree-summary-merge">{{ aheadCommits ?? '—' }}</em></template><template v-if="aheadMerges"><template v-if="aheadCommits !== 0"> · </template>{{ words.mergeCommits }} <em data-test="git-worktree-summary-merges">{{ aheadMerges }}</em></template></span> → {{ wt.state.mergeTarget ?? '—' }}<template v-if="dirty"> · <i>{{ words.dirtyExcluded.replace('{n}', String(dirty)) }}</i></template></template><template v-else><span data-test="git-worktree-summary-merge" hidden>0</span>{{ words.noMerge }}</template></span>
          <span v-if="wt.state.busy === 'merge'" class="spin"><GitIcon name="spin" /></span>
          <button v-else type="button" class="ib" :class="{ pri: open === 'merge' }" data-test="git-open-merge" :disabled="!mergeOn" :title="words.merge" :aria-label="words.merge" @click="toggleOpen('merge')"><GitIcon name="merge" /></button>
        </div>
        <div v-if="open === 'merge' && mergeOn" class="sub">
          <div class="bar"><span class="cnt">{{ words.target }}</span><button type="button" class="pick" :aria-expanded="branchOpen" @click="branchOpen = !branchOpen"><span>{{ wt.state.mergeTarget ?? '—' }}</span><GitIcon name="down" :size="13" /></button></div>
          <template v-if="branchOpen">
            <div v-if="wt.state.mergeTargets.length > 8" class="bar"><input v-model="targetSearch" class="inp" :placeholder="words.targetSearch" :aria-label="words.targetSearch" /><span class="cnt">{{ filteredTargets.length }}/{{ wt.state.mergeTargets.length }}</span></div>
            <div class="list">
              <button v-for="target in filteredTargets" :key="target.name" type="button" class="li" :class="{ sel: target.name === wt.state.mergeTarget }" :disabled="!target.eligible" @click="pickTarget(target.name)"><span class="t">{{ target.name }}</span><span class="r">{{ target.isWorkBase ? words.baseTag : '' }}</span></button>
            </div>
          </template>
          <div class="bar">
            <span class="ad"><template v-if="aheadCommits !== 0 || !aheadMerges">{{ words.commits }} <em>{{ aheadCommits ?? '—' }}</em></template><template v-if="aheadMerges"><template v-if="aheadCommits !== 0"> · </template>{{ words.mergeCommits }} <em>{{ aheadMerges }}</em></template> → {{ wt.state.mergeTarget ?? '—' }}</span>
            <button type="button" class="ib" data-test="git-worktree-entry" data-tab="merge" :title="words.mergeDetails" :aria-label="words.mergeDetails" @click="emit('details', 'merge')"><GitIcon name="diff" /></button>
            <button type="button" class="ib pri" data-test="git-action-merge" :disabled="lockedBase || wt.reasons.value.merge.disabled" :title="words.merge" :aria-label="words.merge" @click="mergeNow"><GitIcon name="ok" /></button>
            <button type="button" class="ib gh2" :title="words.close" :aria-label="words.close" @click="open = null"><GitIcon name="x" /></button>
          </div>
        </div>
      </div>

      <div class="act" :class="{ off: !pushOn && open !== 'push' }">
        <div class="atop">
          <span class="aico"><GitIcon name="push" :size="16" /></span><b>{{ words.push }}</b>
          <span class="ad"><template v-if="rowLock">{{ rowLock }}</template><template v-else-if="mergeRefusedText"><span data-test="git-push-refused">{{ mergeRefusedText }}</span></template><template v-else-if="unpushed">{{ words.toPush }} <em>{{ unpushed }}</em></template><template v-else>{{ words.noPush }}</template></span>
          <span v-if="wt.state.busy === 'push'" class="spin"><GitIcon name="spin" /></span>
          <button v-else type="button" class="ib" :class="{ pri: open === 'push' }" data-test="git-open-push" :disabled="!pushOn" :title="words.push" :aria-label="words.push" @click="toggleOpen('push')"><GitIcon name="push" /></button>
        </div>
        <div v-if="open === 'push' && pushOn" class="sub">
          <div class="bar">
            <span class="ad">{{ words.commits }} <em>{{ unpushed }}</em> → origin/{{ wt.pushRow.value?.target.targetBranch ?? '—' }}</span>
            <button type="button" class="ib pri" data-test="git-action-push" :disabled="lockedBase || wt.reasons.value.push.disabled" :title="words.push" :aria-label="words.push" @click="pushNow"><GitIcon name="ok" /></button>
            <button type="button" class="ib gh2" :title="words.close" :aria-label="words.close" @click="open = null"><GitIcon name="x" /></button>
          </div>
        </div>
      </div>
    </div>

    <div class="gq-last">
      <p v-for="line in noticeLines" :key="line.area" class="gq-notice" :class="'is-' + line.tone" role="status" :data-test="'git-quick-notice-' + line.area">{{ words.just }} · <b>{{ line.text }}</b></p>
    </div>

    <ModalShell :open="errorOpen && rejectLines.length > 0" @close="errorOpen = false">
      <template #header="{ titleId }"><h2 :id="titleId" class="gq-err-title" data-test="git-error-title">{{ stopText }}</h2></template>
      <div class="gq-err" data-test="git-error-window">
        <p v-if="rejectKind === 'workflow'" class="gq-rejnote" data-test="git-reject-same">{{ words.rejWorkflow }}</p>
        <div class="gq-rejlines" data-test="git-reject-lines" tabindex="0"><p v-for="(line, i) in rejectLines" :key="i">{{ line }}</p></div>
      </div>
      <template #footer>
        <div class="gq-err-acts">
          <Button size="sm" data-modal-autofocus data-test="git-error-close" @click="errorOpen = false">{{ words.close }}</Button>
          <Button v-if="rejectLink" size="sm" data-test="git-reject-link" @click="openLink">{{ words.rejLink }}</Button>
          <CopyButton class="gq-err-copy" data-test="git-error-copy" :text="rejectLines.join('\n')" :label="words.copy" :done-label="words.copied" :failed-label="words.copyFailed" />
        </div>
      </template>
    </ModalShell>
  </div>
</template>

<script setup lang="ts">
// the Git tab's run box and individual actions, laid out as the approved
// v16 mockup (mirageglass 9cn8mjxm/v16): scope + Run, one step chain, the message field, a folded
// Run individually list whose rows are icon · name · state · one icon button, the whole row dimmed when it
// has nothing to do. A blocked tab says why in that place instead of a bare 「Working」.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useGitWorktree } from './gitWorktreeSession'
import { useGitPanel } from './gitSession'
import GitConflictCard from './GitConflictCard.vue'
import GitAiResolvingCard from './GitAiResolvingCard.vue'
import GitReviewCard from './GitReviewCard.vue'
import GitIcon from './GitIcon.vue'
import Button from '../../components/ui/Button.vue'
import CopyButton from '../../components/ui/CopyButton.vue'
import ModalShell from '../../components/ui/ModalShell.vue'
import { executionSteps, type GitConflictAi, type GitExecutionScope, type GitExecutionStep } from './gitExecution'
import { worktreeErrorOf } from './api'
import { typeWorktreeMessage } from './worktreeScreen'
import type { MergeRollbackView, WorktreeFile, WorktreeSelection } from './types'
import { nothingToMerge } from './mergeNeed'
// Restore focus on the replacement toggle after Vue updates the DOM.
import { nextTick } from 'vue'
type Fix = 'settings' | 'station' | 'status' | 'files' | 'merge'
type Row = 'commit' | 'merge' | 'push'
const emit = defineEmits<{ details: [tab: 'files' | 'merge' | 'status']; settings: []; station: [] }>()
const { worktree: wt } = useGitWorktree()
const { session } = useGitPanel()
const { locale, t } = useI18n()
const ko: Record<string, string> = { targetSearch: '브랜치 찾기', fileDetails: '파일 상세', mergeDetails: '병합 상세', syncPush: '원격 반영 후 푸시', scope: '실행 범위', commitScope: '커밋만', mergeScope: '병합까지', pushScope: '푸시까지', execute: '실행', running: '실행 중', files: '파일', message: '커밋 메시지 · 비우면 AI 작성', commitMessage: '커밋 메시지', target: '대상', search: '파일 찾기', all: '전체 선택', individual: '개별 실행', commit: '커밋', update: '받아오기', merge: '병합', push: '푸시', continue: '계속', retry: '다시 시도', cancelRun: '중단', complete: '완료', remaining: '완료 · 남은 변경 있음', stoppedAt: '{step}에서 멈춤', waitConflict: '{step} 충돌 · AI를 골라 해결하면 이어서 진행', waitConflictN: '{step} 충돌 {n}개 · AI를 골라 해결하면 이어서 진행', waitClosed: '{step} 충돌 · 상태 확인 중', waitAi: '{step} 충돌 · AI 해결 중', waitAiFailed: '{step} 충돌 · AI 해결 실패 · {why}', aiWhyDropped: '한쪽 변경이 빠짐', aiWhyLines: '빠진 줄 {n}개', aiWhyMarkers: '충돌 표시가 남음', aiWhyEnded: '해결하지 못하고 끝남', aiWhyCancelled: '중지됨', stopped: '알 수 없는 이유', code: '코드', commitFirst: '커밋 필요', commitContinue: '커밋하고 계속', close: '닫기', changedFiles: '변경 파일', noCommit: '커밋할 파일 없음', baseChanged: '베이스 변경', noFetch: '받을 커밋 없음', commits: '커밋', dirtyExcluded: '미커밋 파일 {n} 제외', noMerge: '병합할 커밋 없음', noMergeChange: '병합할 변경 없음', mergeCommits: '머지 커밋', mergeSame: '머지 커밋 {n}개 · 병합해도 {target} 내용이 같음', mergeChanges: '머지 커밋 {n} · 병합하면 {target} 내용이 바뀜', toPush: '푸시할 커밋', noPush: '푸시할 커밋 없음', baseTag: '베이스', just: '방금', lockBusy: '실행 중', lockConflict: '충돌 해결 중', lockUnknown: '지금 Git 작업 불가', sessionOpen: '열린 Git 세션', sessionHint: '이 세션을 끝내야 커밋·받아오기·병합·푸시 가능', sessionAbort: '세션 중단', sessionAbortSure: '중단 확인 · 한 번 더', sessionRefused: '중단 안 됨', fix_settings: 'Git 설정', fix_station: 'Git 스테이션 열기', fix_status: '상태 보기', fix_files: '파일 보기', fix_merge: '병합 상세', updateSkipped: '받아오기 건너뜀', rejRemoteAhead: '푸시 거절됨 · 원격에 새 커밋', rejNetwork: '푸시 실패 · 연결 끊김', rejAuth: '푸시 권한 없음 · 인증 정보 확인', rejAuthStop: '푸시 권한 없음', rejHead: '푸시 거절됨 · {why}', rej_protected_branch: '보호 브랜치', rej_rule: '저장소 규칙 위반', rej_large_file: '파일 크기 제한 초과', rej_other: '원격이 거절함', rej_workflow: '토큰에 Workflows 권한 없음', rejWorkflow: 'GitHub 토큰에서 Workflows 권한을 켠 뒤 [다시 푸시]', rejLink: '링크 열기', pushAgain: '다시 푸시', rbOpen: '로컬 병합 되돌리기', rbTitle: '로컬 병합 되돌리기 · {target} → origin/{target}', rbRemoved: '빼는 병합', rbKept: '그대로 두는 것', rbKeptText: 'Flow 브랜치 · 빼는 커밋은 백업 ref에 남음', rbOthers: '같이 빠지는 다른 Flow 병합', rbCommits: '커밋 {n}개', rbTruncated: '목록에는 앞의 {shown}개만 표시됨 · 되돌리면 표시되지 않은 커밋까지 모두 빠짐 (빠지는 커밋 전체 {total}개)', rbTruncatedNoTotal: '목록에는 앞의 {shown}개만 표시됨 · 되돌리면 표시되지 않은 커밋까지 모두 빠짐', rbConfirm: '되돌리기', rbLoading: '미리보기 불러오는 중', rbFailed: '되돌리지 못함', rbDone: '로컬 병합 되돌림 · {target} = 원격', rbNext: 'Flow에서 고친 뒤 [푸시까지]를 다시 실행', rb_remote_branch_missing: '원격에 이 브랜치가 없음', rb_not_ahead: '로컬이 원격보다 앞서지 않음', rb_not_fast_forward: '원격에도 새 커밋이 있어 되돌릴 수 없음', rb_absorbed_by_flow: '다른 Flow가 이미 받아가서 되돌릴 수 없음', rb_local_tip_changed: '미리보기 뒤 로컬 브랜치가 바뀜 · 다시 열기', rb_untracked_in_way: '추적하지 않는 파일이 막고 있음', rb_target_worktree_dirty: '대상 브랜치 작업 트리에 변경 있음', rb_git_busy: '다른 Git 작업 중' }
const en: Record<string, string> = { targetSearch: 'Find branches', fileDetails: 'File details', mergeDetails: 'Merge details', syncPush: 'Sync remote and push', scope: 'Scope', commitScope: 'Commit', mergeScope: 'Through merge', pushScope: 'Through push', execute: 'Run', running: 'Running', files: 'Files', message: 'Commit message · AI writes if blank', commitMessage: 'Commit message', target: 'Target', search: 'Find files', all: 'Select all', individual: 'Individual actions', commit: 'Commit', update: 'Update', merge: 'Merge', push: 'Push', continue: 'Continue', retry: 'Retry', cancelRun: 'Stop', complete: 'Done', remaining: 'Done · changes remain', stoppedAt: 'Stopped at {step}', waitConflict: '{step} conflict · pick an AI to resolve it and the run continues', waitConflictN: '{step} conflict · {n} left · pick an AI to resolve it and the run continues', waitClosed: '{step} conflict · checking', waitAi: '{step} conflict · AI resolving', waitAiFailed: '{step} conflict · AI failed · {why}', aiWhyDropped: 'one side was dropped', aiWhyLines: '{n} lines missing', aiWhyMarkers: 'conflict markers left', aiWhyEnded: 'ended unresolved', aiWhyCancelled: 'stopped', stopped: 'Unknown reason', code: 'Code', commitFirst: 'commit first', commitContinue: 'Commit and continue', close: 'Close', changedFiles: 'Changed files', noCommit: 'Nothing to commit', baseChanged: 'Base changes', noFetch: 'Nothing to update', commits: 'Commits', dirtyExcluded: '{n} uncommitted excluded', noMerge: 'Nothing to merge', noMergeChange: 'No changes to merge', mergeCommits: 'Merge commits', mergeSame: '{n} merge commits · merging leaves {target} unchanged', mergeChanges: 'Merge commits {n} · merging changes {target}', toPush: 'To push', noPush: 'Nothing to push', baseTag: 'base', just: 'Just now', lockBusy: 'Running', lockConflict: 'Resolving conflict', lockUnknown: 'Git actions unavailable now', sessionOpen: 'Open Git session', sessionHint: 'End this session to commit, update, merge or push', sessionAbort: 'Abort session', sessionAbortSure: 'Confirm abort · press again', sessionRefused: 'Abort refused', fix_settings: 'Git settings', fix_station: 'Open Git station', fix_status: 'View status', fix_files: 'View files', fix_merge: 'Merge details', updateSkipped: 'Update skipped', rejRemoteAhead: 'Push rejected · remote has new commits', rejNetwork: 'Push failed · connection lost', rejAuth: 'No push permission · check credentials', rejAuthStop: 'No push permission', rejHead: 'Push rejected · {why}', rej_protected_branch: 'protected branch', rej_rule: 'repository rule violation', rej_large_file: 'file size limit exceeded', rej_other: 'rejected by the remote', rej_workflow: 'token lacks the Workflows permission', rejWorkflow: 'Turn on the Workflows permission of the GitHub token, then [Push again]', rejLink: 'Open link', pushAgain: 'Push again', rbOpen: 'Roll back local merge', rbTitle: 'Roll back local merge · {target} → origin/{target}', rbRemoved: 'Merges taken out', rbKept: 'Left as is', rbKeptText: 'Flow branches · the removed commits stay in a backup ref', rbOthers: 'Merges of other Flows removed with them', rbCommits: '{n} commits', rbTruncated: 'Only the first {shown} are listed · rolling back also removes the commits not shown (all {total} commits leave)', rbTruncatedNoTotal: 'Only the first {shown} are listed · rolling back also removes the commits not shown', rbConfirm: 'Roll back', rbLoading: 'Reading preview', rbFailed: 'Not rolled back', rbDone: 'Local merge rolled back · {target} = remote', rbNext: 'Fix it in the Flow, then run [Through push] again', rb_remote_branch_missing: 'The remote has no such branch', rb_not_ahead: 'Local is not ahead of the remote', rb_not_fast_forward: 'The remote has new commits too, cannot roll back', rb_absorbed_by_flow: 'Another Flow already took these commits, cannot roll back', rb_local_tip_changed: 'The local branch changed after the preview · open again', rb_untracked_in_way: 'Untracked files are in the way', rb_target_worktree_dirty: 'The target branch worktree has changes', rb_git_busy: 'Another Git operation running' }
const ja: Record<string, string> = { targetSearch: 'ブランチを検索', fileDetails: 'ファイル詳細', mergeDetails: 'マージ詳細', syncPush: 'リモートを反映してプッシュ', scope: '実行範囲', commitScope: 'コミットのみ', mergeScope: 'マージまで', pushScope: 'プッシュまで', execute: '実行', running: '実行中', files: 'ファイル', message: 'コミットメッセージ · 空欄なら AI が作成', commitMessage: 'コミットメッセージ', target: '対象', search: 'ファイルを検索', all: 'すべて選択', individual: '個別実行', commit: 'コミット', update: '取り込み', merge: 'マージ', push: 'プッシュ', continue: '続行', retry: '再試行', cancelRun: '中断', complete: '完了', remaining: '完了 · 未反映の変更あり', stoppedAt: '{step}で停止', waitConflict: '{step}の競合 · AI を選んで解決すると続行', waitConflictN: '{step}の競合 {n}件 · AI を選んで解決すると続行', waitClosed: '{step}の競合 · 状態を確認中', waitAi: '{step}の競合 · AI が解決中', waitAiFailed: '{step}の競合 · AI 解決失敗 · {why}', aiWhyDropped: '片側の変更が欠落', aiWhyLines: '欠落 {n} 行', aiWhyMarkers: '競合マーカーが残存', aiWhyEnded: '解決できずに終了', aiWhyCancelled: '停止', stopped: '原因不明', code: 'コード', commitFirst: 'コミット必要', commitContinue: 'コミットして続行', close: '閉じる', changedFiles: '変更ファイル', noCommit: 'コミットするファイルなし', baseChanged: 'ベース変更', noFetch: '取り込むコミットなし', commits: 'コミット', dirtyExcluded: '未コミット {n} 件を除外', noMerge: 'マージするコミットなし', noMergeChange: 'マージする変更なし', mergeCommits: 'マージコミット', mergeSame: 'マージコミット {n} 件 · マージしても {target} の内容は同じ', mergeChanges: 'マージコミット {n} · マージすると {target} の内容が変わる', toPush: 'プッシュするコミット', noPush: 'プッシュするコミットなし', baseTag: 'ベース', just: 'たった今', lockBusy: '実行中', lockConflict: '競合を解決中', lockUnknown: '今は Git 作業不可', sessionOpen: '開いている Git セッション', sessionHint: 'このセッションを終えるとコミット・取り込み・マージ・プッシュ可能', sessionAbort: 'セッション中断', sessionAbortSure: '中断を確認 · もう一度', sessionRefused: '中断できない', fix_settings: 'Git 設定', fix_station: 'Git ステーションを開く', fix_status: '状態を見る', fix_files: 'ファイルを見る', fix_merge: 'マージ詳細', updateSkipped: '取り込みスキップ', rejRemoteAhead: 'プッシュ拒否 · リモートに新しいコミット', rejNetwork: 'プッシュ失敗 · 接続が切断', rejAuth: 'プッシュ権限なし · 認証情報を確認', rejAuthStop: 'プッシュ権限なし', rejHead: 'プッシュ拒否 · {why}', rej_protected_branch: '保護ブランチ', rej_rule: 'リポジトリのルール違反', rej_large_file: 'ファイルサイズ上限超過', rej_other: 'リモートが拒否', rej_workflow: 'トークンに Workflows 権限なし', rejWorkflow: 'GitHub トークンの Workflows 権限を有効にしてから [再プッシュ]', rejLink: 'リンクを開く', pushAgain: '再プッシュ', rbOpen: 'ローカルマージを取り消す', rbTitle: 'ローカルマージを取り消す · {target} → origin/{target}', rbRemoved: '外すマージ', rbKept: 'そのまま残すもの', rbKeptText: 'Flow ブランチ · 外すコミットはバックアップ ref に残る', rbOthers: '一緒に外れる他の Flow のマージ', rbCommits: 'コミット {n} 件', rbTruncated: '一覧には先頭の {shown} 件のみ表示 · 取り消すと表示されていないコミットもすべて外れる (外れるコミット全体 {total} 件)', rbTruncatedNoTotal: '一覧には先頭の {shown} 件のみ表示 · 取り消すと表示されていないコミットもすべて外れる', rbConfirm: '取り消す', rbLoading: 'プレビューを読み込み中', rbFailed: '取り消せない', rbDone: 'ローカルマージを取り消し · {target} = リモート', rbNext: 'Flow で直してから [プッシュまで] を再実行', rb_remote_branch_missing: 'リモートにこのブランチがない', rb_not_ahead: 'ローカルがリモートより進んでいない', rb_not_fast_forward: 'リモートにも新しいコミットがあり取り消せない', rb_absorbed_by_flow: '他の Flow が取り込み済みで取り消せない', rb_local_tip_changed: 'プレビュー後にローカルブランチが変わった · 開き直す', rb_untracked_in_way: '未追跡ファイルが妨げている', rb_target_worktree_dirty: '対象ブランチの作業ツリーに変更あり', rb_git_busy: '別の Git 作業中' }
// Why a run stopped, in words, with what can be done about it on this screen. `stop` is the same reason without the advice at
// its end, for the stop line, whose buttons say what to do; the notices and the folded run keep the whole sentence.
type Said = { ko: string; en: string; ja: string }
type Reason = Said & { fixes?: Fix[]; stop?: Said }
const REASONS: Record<string, Reason> = {
  base_dirty: { ko: '베이스에 커밋 안 한 수정 파일 있음', en: 'Base has uncommitted edits', ja: 'ベースに未コミットの変更あり', fixes: ['status'] },
  git_error: { ko: '원격에서 받지 못함 · 인증 정보나 네트워크 확인', en: 'Fetch failed · check credentials or network', ja: '取得失敗 · 認証情報かネットワークを確認', stop: { ko: '원격에서 받지 못함', en: 'Fetch failed', ja: '取得失敗' }, fixes: ['settings'] },
  base_diverged: { ko: '베이스에 원격에 없는 커밋 있음', en: 'Base has commits not on remote', ja: 'ベースにリモートにないコミットあり', fixes: ['station'] },
  group_work_base_unverified: { ko: '작업 베이스 미확인 · 관리자 확인 필요', en: 'Work base unconfirmed · admin check needed', ja: '作業ベース未確認 · 管理者の確認が必要', stop: { ko: '작업 베이스 미확인', en: 'Work base unconfirmed', ja: '作業ベース未確認' }, fixes: ['station'] },
  group_work_base_diverged: { ko: '작업 베이스 이력 불일치', en: 'Work base history mismatch', ja: '作業ベースの履歴が不一致', fixes: ['station'] },
  group_work_base_source_rewritten: { ko: '작업 베이스가 초기화되거나 이력이 바뀜', en: 'Work base reset or rewritten', ja: '作業ベースがリセットまたは書き換え済み', fixes: ['station'] },
  group_work_base_record_failed: { ko: '작업 베이스 기록 실패', en: 'Work base record failed', ja: '作業ベースの記録に失敗' },
  merge_conflict_open: { ko: '다른 Flow 충돌이 베이스 사용 중', en: 'Another Flow\'s conflict holds the base', ja: '別 Flow の競合がベースを使用中', fixes: ['station'] },
  git_busy: { ko: '다른 Git 작업 중', en: 'Another Git operation running', ja: '別の Git 作業が実行中' },
  group_lease_active: { ko: 'AI 작업 중', en: 'AI task in progress', ja: 'AI 作業中' },
  run_already_active: { ko: 'AI 실행 중 · Git 잠김', en: 'AI run active · Git locked', ja: 'AI 実行中 · Git ロック中' },
  branch_merge_claim_active: { ko: '브랜치 병합 중', en: 'Branch merge in progress', ja: 'ブランチのマージ中' },
  invalid_state: { ko: '끝나지 않은 받아오기 있음', en: 'Unfinished update open', ja: '未完了の取り込みあり', fixes: ['status'] },
  git_unavailable: { ko: '서버 Git 사용 불가 · 관리자 문의', en: 'Git unavailable on server · contact admin', ja: 'サーバーで Git 使用不可 · 管理者に連絡', stop: { ko: '서버 Git 사용 불가', en: 'Git unavailable on server', ja: 'サーバーで Git 使用不可' } },
  group_untracked_conflict: { ko: '작업 파일이 받아오기를 막음', en: 'Workspace files block the update', ja: '作業ファイルが取り込みを妨げている', fixes: ['files'] },
  network: { ko: '서버 연결 실패', en: 'Server unreachable', ja: 'サーバー接続失敗' },
  forbidden: { ko: '권한 없음', en: 'No permission', ja: '権限なし' },
  update_unconfirmed: { ko: '받아오기 결과 확인 안 됨', en: 'Update result unconfirmed', ja: '取り込み結果を確認できない', fixes: ['status'] },
  update_unavailable: { ko: '받아오기 미지원 서버', en: 'Server does not support update', ja: '取り込み非対応のサーバー' },
  status_unavailable: { ko: 'Git 상태 읽기 실패', en: 'Could not read Git status', ja: 'Git 状態の読み取り失敗', fixes: ['status'] },
  merge_result_missing: { ko: '병합 결과 없음 · 병합부터 다시 실행', en: 'No merge result · run the merge again', ja: 'マージ結果なし · マージから再実行', stop: { ko: '병합 결과 없음', en: 'No merge result', ja: 'マージ結果なし' }, fixes: ['merge'] },
  nothing_selected: { ko: '선택한 파일 없음', en: 'No files selected', ja: '選択したファイルなし', fixes: ['files'] },
  nothing_staged: { ko: 'Stage된 파일 없음', en: 'Nothing staged', ja: 'Stage されたファイルなし', fixes: ['files'] },
  commit_unconfirmed: { ko: '커밋 결과 확인 안 됨', en: 'Commit result unconfirmed', ja: 'コミット結果を確認できない', fixes: ['status'] },
  merge_unconfirmed: { ko: '병합 결과 확인 안 됨', en: 'Merge result unconfirmed', ja: 'マージ結果を確認できない', fixes: ['merge'] },
  push_unconfirmed: { ko: '푸시 결과 확인 안 됨', en: 'Push result unconfirmed', ja: 'プッシュ結果を確認できない', fixes: ['merge'] },
  merge_blocked: { ko: '지금 병합 불가', en: 'Merge blocked now', ja: '今はマージ不可', fixes: ['merge'] },
  push_blocked: { ko: '지금 푸시 불가', en: 'Push blocked now', ja: '今はプッシュ不可', fixes: ['merge'] },
  remote_sync_required: { ko: '원격 반영 필요', en: 'Remote sync required', ja: 'リモートの反映が必要' },
  worktree_changed: { ko: '실행 중 파일이 바뀜', en: 'Files changed during run', ja: '実行中にファイルが変更された', fixes: ['files'] },
  context_changed: { ko: 'Flow가 바뀜', en: 'Flow changed', ja: 'Flow が変わった' },
  request_failed: { ko: '요청 실패', en: 'Request failed', ja: 'リクエスト失敗' },
  push_authentication_required: { ko: '푸시 권한 없음 · 인증 정보 확인', en: 'No push permission · check credentials', ja: 'プッシュ権限なし · 認証情報を確認', stop: { ko: '푸시 권한 없음', en: 'No push permission', ja: 'プッシュ権限なし' }, fixes: ['settings'] },
  push_protected_branch: { ko: '보호 브랜치 · 푸시 불가', en: 'Protected branch · cannot push', ja: '保護ブランチ · プッシュ不可' },
  push_rejected: { ko: '푸시 거절됨', en: 'Push rejected', ja: 'プッシュ拒否' },
  merge_conflict: { ko: '충돌 · 위에서 해결 후 계속', en: 'Conflict · resolve above, then continue', ja: '競合 · 上で解決して続行', stop: { ko: '충돌', en: 'Conflict', ja: '競合' } },
  uncommitted_changes: { ko: '커밋 안 한 파일 있음', en: 'Uncommitted files present', ja: '未コミットのファイルあり', fixes: ['files'] },
  commit_message_required: { ko: '커밋 메시지 필요 (AI 작성 꺼짐)', en: 'Commit message required (AI writing off)', ja: 'コミットメッセージが必要 (AI 作成オフ)' },
  queued: { ko: '다른 Git 작업 대기 중', en: 'Waiting for another Git operation', ja: '別の Git 作業を待機中' },
  session_open: { ko: '충돌·받아오기 처리 중 · 위 카드에서 진행', en: 'Conflict / update in progress · continue in the card above', ja: '競合・取り込みの処理中 · 上のカードで進める', stop: { ko: '충돌·받아오기 처리 중', en: 'Conflict / update in progress', ja: '競合・取り込みの処理中' } },
  // The run's conflict session (Fetch or Merge) was aborted instead of resolved.
  merge_aborted: { ko: '충돌 세션 중단됨 · 다시 실행하면 처음부터 확인', en: 'Conflict session aborted · run again to start over', ja: '競合セッション中断 · 再実行で最初から確認', stop: { ko: '충돌 세션 중단됨', en: 'Conflict session aborted', ja: '競合セッション中断' } },
}
// why a remote git command (fetch of the update step, fetch around a push, ...) still
// failed after the server's own retries — the run's `detail`, a passed-over update's `skippedDetail`, or an individual
// action's error `cause` beside `git_error`. An unknown cause keeps the generic git_error wording above.
const FETCH_CAUSES: Record<string, Reason> = {
  timeout: { ko: '원격 응답 없음(시간 초과) · 자동 재시도 후에도 실패', en: 'Remote did not answer (timeout) · failed after automatic retries', ja: 'リモート応答なし(タイムアウト) · 自動再試行後も失敗', stop: { ko: '원격 응답 없음', en: 'Remote did not answer', ja: 'リモート応答なし' } },
  network: { ko: '원격에 연결하지 못함 · 네트워크 확인', en: 'Could not reach the remote · check the network', ja: 'リモートに接続できない · ネットワークを確認', stop: { ko: '원격에 연결하지 못함', en: 'Could not reach the remote', ja: 'リモートに接続できない' } },
  auth: { ko: '원격 인증 실패 · Git 설정 확인', en: 'Remote authentication failed · check Git settings', ja: 'リモート認証失敗 · Git 設定を確認', stop: { ko: '원격 인증 실패', en: 'Remote authentication failed', ja: 'リモート認証失敗' }, fixes: ['settings'] },
  ref_lock: { ko: '다른 받아오기와 겹침 · 다시 시도', en: 'Overlapped another fetch · retry', ja: '別の取得と重なった · 再試行', stop: { ko: '다른 받아오기와 겹침', en: 'Overlapped another fetch', ja: '別の取得と重なった' } },
  index_lock: { ko: '잠금 파일 남음 · 잠시 뒤 다시 시도', en: 'Lock file left · retry shortly', ja: 'ロックファイル残存 · 少し後に再試行', stop: { ko: '잠금 파일 남음', en: 'Lock file left', ja: 'ロックファイル残存' }, fixes: ['status'] },
}
// a run that stopped in its COMMIT step on git_error failed locally (the server
// already cleared a stale lock file when it could prove no git used it), so it never says 「원격에서 받지 못함」.
const COMMIT_CAUSES: Record<string, Reason> = {
  index_lock: { ko: '커밋 실패 · 잠금 파일 남음 · 잠시 뒤 다시 시도', en: 'Commit failed · lock file left · retry shortly', ja: 'コミット失敗 · ロックファイル残存 · 少し後に再試行', stop: { ko: '커밋 실패 · 잠금 파일 남음', en: 'Commit failed · lock file left', ja: 'コミット失敗 · ロックファイル残存' }, fixes: ['status'] },
  ref_lock: { ko: '커밋 실패 · 브랜치 잠금 남음 · 잠시 뒤 다시 시도', en: 'Commit failed · branch lock left · retry shortly', ja: 'コミット失敗 · ブランチロック残存 · 少し後に再試行', stop: { ko: '커밋 실패 · 브랜치 잠금 남음', en: 'Commit failed · branch lock left', ja: 'コミット失敗 · ブランチロック残存' }, fixes: ['status'] },
  timeout: { ko: '커밋 실패 · Git 시간 초과', en: 'Commit failed · Git timed out', ja: 'コミット失敗 · Git タイムアウト', fixes: ['status'] },
  unknown: { ko: '커밋 실패 · Git 오류', en: 'Commit failed · Git error', ja: 'コミット失敗 · Git エラー', fixes: ['status'] },
}
// Only the two fields it reads: `plan` is a readonly (deep) execution whose `steps` is a readonly array,
// which does not fit `Readonly<GitExecution>` and broke `vue-tsc -b`.
function causeReason(code: string | null | undefined, cause: unknown) {
  return code === 'git_error' && typeof cause === 'string' && cause ? FETCH_CAUSES[cause] : undefined
}
function stopReason(p: { readonly error?: string | null; readonly detail?: string | null; readonly steps?: readonly string[]; readonly cursor?: number } | null | undefined) {
  if (!p?.error) return undefined
  if (p.error === 'git_error' && p.steps && typeof p.cursor === 'number' && p.steps[p.cursor] === 'commit') {
    return (p.detail ? COMMIT_CAUSES[p.detail] : undefined) ?? COMMIT_CAUSES.unknown
  }
  return (p.error === 'git_error' && p.detail ? FETCH_CAUSES[p.detail] : undefined) ?? REASONS[p.error]
}
// the open session's kind (git_merge_session.kind), as the Git tab names it.
const SESSION_KINDS: Record<string, { ko: string; en: string; ja: string }> = {
  merge: { ko: '병합 충돌', en: 'merge conflict', ja: 'マージ競合' },
  group_update: { ko: '받아오기 충돌', en: 'update conflict', ja: '取り込み競合' },
  tr_revert: { ko: 'TR 되돌리기 충돌', en: 'TR revert conflict', ja: 'TR 取り消し競合' },
  tr_reapply: { ko: 'TR 다시 적용 충돌', en: 'TR reapply conflict', ja: 'TR 再適用競合' },
  branch_merge: { ko: '브랜치 병합', en: 'branch merge', ja: 'ブランチのマージ' },
  graph_attempt_merge: { ko: '카드 결과 병합', en: 'card result merge', ja: 'カード結果のマージ' },
}
const lang = computed<'ko' | 'ja' | 'en'>(() => locale.value.startsWith('ko') ? 'ko' : locale.value.startsWith('ja') ? 'ja' : 'en')
const words = computed(() => ({ ko, ja, en })[lang.value])
const scopes: GitExecutionScope[] = ['commit', 'merge', 'push']
// Labels for a cancelled resolver, the last run toggle, the file list and the error window.
Object.assign(ko, { waitAiStopped: '{step} 충돌 · AI 해결 중지됨', runUnfold: '지난 실행 펼치기', runFold: '지난 실행 접기', pickFiles: '파일 선택', errorOpen: '오류 보기', copy: '복사', copied: '복사됨', copyFailed: '복사 실패' })
Object.assign(en, { waitAiStopped: '{step} conflict · AI resolve stopped', runUnfold: 'Show the last run', runFold: 'Fold the last run', pickFiles: 'Select files', errorOpen: 'View error', copy: 'Copy', copied: 'Copied', copyFailed: 'Copy failed' })
Object.assign(ja, { waitAiStopped: '{step} 競合 · AI 解決を停止', runUnfold: '前回の実行を表示', runFold: '前回の実行を畳む', pickFiles: 'ファイルを選択', errorOpen: 'エラーを見る', copy: 'コピー', copied: 'コピーしました', copyFailed: 'コピー失敗' })
const scope = ref<GitExecutionScope>('push')
const filesOpen = ref(false)
const each = ref(false)
const open = ref<Row | null>(null)
const branchOpen = ref(false)
const excluded = ref<string[]>([])
const search = ref('')
const targetSearch = ref('')
const filteredTargets = computed(() => wt.state.mergeTargets.filter(x => x.name === wt.state.mergeTarget || x.name.toLowerCase().includes(targetSearch.value.toLowerCase())).sort((a, b) => Number(b.name === wt.state.mergeTarget) - Number(a.name === wt.state.mergeTarget) || Number(b.isWorkBase) - Number(a.isWorkBase)))
const files = computed(() => wt.state.status?.files.filter(f => f.canStage || f.canUnstage) ?? [])
const filteredFiles = computed(() => files.value.filter(f => f.path.toLowerCase().includes(search.value.toLowerCase())))
const selectedCount = computed(() => files.value.filter(f => !excluded.value.includes(f.path)).length)
const plan = computed(() => wt.state.execution)
const paused = computed(() => plan.value?.status === 'stopped')
const ended = computed(() => plan.value?.status === 'complete' || plan.value?.status === 'remaining')
// the server run is parked on a conflict session (its merge id) until it is resolved or aborted.
const waiting = computed(() => plan.value?.status === 'running' && plan.value.mergeId != null)
// The run box hosts the group's conflict / AI / review card exactly while a run is running or stopped; otherwise the
// Exception list does (DesignerGitPanel passes the same rule to it as `execution-active`), so it is never shown twice.
const hostsCard = computed(() => plan.value?.status === 'running' || paused.value)
const busy = computed(() => !!wt.state.busy || !!session.state.busy)
// Only the run itself is said and pressed while it works; a wait on a conflict session is not one of these.
const running = computed(() => !!plan.value && !paused.value && !waiting.value && (busy.value || plan.value.status === 'running'))
const conflict = computed(() => ['conflict', 'ai', 'review', 'unsupported'].includes(session.groupCard.value ?? ''))
const blocker = computed(() => wt.state.status?.blockers[0]?.code ?? wt.state.merge?.graph?.blocker ?? null)
// What stops every control (an action runs, a conflict / blocker, a 403, no status yet). The write controls (commit, update,
// the run) are also off while project.git.write is refused; merge and Push are decided by project.git.merge alone
// (wt.reasons), so a reviewer (merge, no write) keeps them and a developer (write, no merge) loses them.
const lockedBase = computed(() => busy.value || conflict.value || !!blocker.value || wt.state.forbidden || wt.state.statusLoad !== 'ready')
const disabled = computed(() => lockedBase.value || session.state.readOnly)
// A run of the merge / push scope goes on to merge, so it also needs project.git.merge.
const executeNeedsMerge = computed(() => scope.value !== 'commit' && session.state.mergeReadOnly)
// Why the merge and Push rows are off for the merge permission: the server's own sentence, else the generic wording.
const mergeRefusedText = computed(() => session.state.mergeReadOnly ? (session.state.mergeReason ?? t('gui.git.reason.merge_read_only')) : '')
// The counts the mockup shows on each row; null = not read yet (the row then stays usable).
const dirty = computed(() => wt.state.status?.counts.changed ?? 0)
const behind = computed<number | null>(() => wt.state.merge?.workBaseBehind ?? null)
const ahead = computed<number | null>(() => wt.state.merge?.aheadOfTarget ?? null)
// Non-merge / merge commits; without the server's split the whole count stays the non-merge one.
const split = computed(() => wt.state.merge?.aheadCommits != null && wt.state.merge.aheadMerges != null)
const aheadCommits = computed<number | null>(() => split.value ? wt.state.merge!.aheadCommits! : ahead.value)
const aheadMerges = computed(() => split.value ? wt.state.merge!.aheadMerges! : 0)
const mergeNothing = computed(() => !!wt.state.merge && nothingToMerge(wt.state.merge))
// Only merge commits that leave the target unchanged.
const emptyMerges = computed(() => mergeNothing.value && ahead.value !== 0)
const mergeTip = computed(() => {
  const target = wt.state.mergeTarget ?? '—'
  if (emptyMerges.value) return words.value.mergeSame.replace('{n}', String(aheadMerges.value || (ahead.value ?? 0))).replace('{target}', target)
  if (ahead.value !== 0 && aheadCommits.value === 0 && aheadMerges.value > 0) return words.value.mergeChanges.replace('{n}', String(aheadMerges.value)).replace('{target}', target)
  return undefined
})
// the summary line shows one number like its neighbours — the non-merge commits, or the
// merge commits when they are all there is. The split stays in the Merge row and in this cell's tooltip.
const summaryAhead = computed<number | null>(() => aheadCommits.value === 0 && aheadMerges.value > 0 ? aheadMerges.value : aheadCommits.value)
const summaryMergeTip = computed(() => {
  if (mergeTip.value || ahead.value === 0 || !aheadCommits.value || !aheadMerges.value) return mergeTip.value
  return `${words.value.commits} ${aheadCommits.value} · ${words.value.mergeCommits} ${aheadMerges.value}`
})
const unpushed = computed(() => wt.pushRow.value?.remote.localAheadCount ?? 0)
const mergeTodo = computed(() => (mergeNothing.value ? 0 : ahead.value ?? 1) + (selectedCount.value ? 1 : 0) + (behind.value ? 1 : 0))
const pushTodo = computed(() => unpushed.value + mergeTodo.value)
const idleSteps = computed(() => executionSteps(scope.value))
// The steps a finished run did that still hold: a new file, base commit or commit turns the step and all after it into counts again.
const settled = computed<GitExecutionStep[]>(() => {
  const p = plan.value
  const done: GitExecutionStep[] = []
  if (!p || !ended.value) return done
  const left = { commit: dirty.value > 0, update: !!behind.value, merge: !mergeNothing.value && ahead.value !== 0, push: unpushed.value > 0 }
  for (const step of idleSteps.value) {
    if (!p.completed.includes(step)) break
    if (p.skipped?.[step]) continue
    if (left[step]) break
    done.push(step)
  }
  return done
})
function reasonText(code: string | null | undefined): string | null {
  const r = code ? REASONS[code] : undefined
  return r ? r[lang.value] : null
}
// What stops the tab now, said in place of the box contents and each row's state (never a bare 「Working」).
// the open session that blocks the tab while no conflict / review card shows it.
const openSession = computed(() => {
  if (conflict.value) return null
  const b = wt.state.status?.blockers.find((x) => x.code === 'session_open')
  return b ? { sessionKind: b.sessionKind ?? null, mergeId: b.mergeId ?? null } : null
})
// The run is what the box is about: it works, has stopped, or waits on a session whose card is shown.
const active = computed(() => !!plan.value && (busy.value || paused.value || (waiting.value ? !openSession.value : running.value)))
const sessionKindText = computed(() => {
  const kind = openSession.value?.sessionKind
  return kind ? SESSION_KINDS[kind]?.[lang.value] ?? kind : null
})
const sessionBusy = ref(false)
const abortAsk = ref(false)
const abortRefused = ref('')
async function abortSession() {
  const gid = wt.ticket()?.groupId
  const mergeId = openSession.value?.mergeId
  if (!gid || mergeId == null || sessionBusy.value) return
  if (!abortAsk.value) { abortAsk.value = true; abortRefused.value = ''; return }
  abortAsk.value = false
  sessionBusy.value = true
  try {
    const refused = await session.abortOpenSession({ groupId: gid, mergeId })
    abortRefused.value = refused
      ? `${words.value.sessionRefused} · ${reasonText(refused.code) ?? refused.code}${refused.reason ? ' · ' + refused.reason : ''}`
      : ''
  } finally {
    sessionBusy.value = false
    wt.refresh()
  }
}
watch([() => wt.ticket()?.groupId, () => openSession.value?.mergeId], () => { abortAsk.value = false; abortRefused.value = '' })
const lockText = computed(() => {
  if (openSession.value) {
    const id = openSession.value.mergeId !== null ? ` #${openSession.value.mergeId}` : ''
    return `${words.value.sessionOpen} · ${sessionKindText.value ?? words.value.lockUnknown}${id}`
  }
  if (blocker.value) return reasonText(blocker.value) ?? `${words.value.lockUnknown} · ${blocker.value}`
  if (conflict.value) return words.value.lockConflict
  if (busy.value) return words.value.lockBusy
  return ''
})
const rowLock = computed(() => lockText.value && !wt.state.busy ? lockText.value : '')
const commitOn = computed(() => !disabled.value && dirty.value > 0)
// The base count is local knowledge: only a fetch learns of new remote commits, so Fetch stays
// usable at 0 (the row is dimmed, as the mockup's 「받을 커밋 없음」).
const updateOn = computed(() => !disabled.value && !dirty.value)
const mergeOn = computed(() => !lockedBase.value && !wt.reasons.value.merge.disabled && !(mergeNothing.value && !wt.state.merge?.recovery))
const pushOn = computed(() => !lockedBase.value && !wt.reasons.value.push.disabled)
// Why the update was passed over, in words.
function skippedUpdateWhy(p: { readonly skipped?: Partial<Record<string, string>>; readonly skippedDetail?: Partial<Record<string, string>> }): string | null {
  const code = p.skipped?.update
  return code ? causeReason(code, p.skippedDetail?.update)?.[lang.value] ?? reasonText(code) : null
}
const resultTitle = computed(() => {
  const p = plan.value
  if (!p) return ''
  // A finished run says only that Fetch was passed over: the cause may be fixed by now, so it is left to the hover (skipTitle).
  if (p.status === 'complete') return p.skipped?.update ? words.value.updateSkipped : words.value.complete
  if (p.status === 'remaining') return p.skipped?.update ? `${words.value.remaining} · ${words.value.updateSkipped}` : words.value.remaining
  const why = skippedUpdateWhy(p)
  const step = p.steps[p.cursor]
  const stopped = words.value.stoppedAt.replace('{step}', step ? words.value[step] : '—')
  if (!p.skipped?.update || p.status !== 'stopped') return stopped
  // A run that passed the update over and then stopped (e.g. Push) says so too. The stop reason follows on the same
  // line (resultText), so the skip's reason is left out when it is the very same sentence.
  const same = why != null && why === stopReason(p)?.[lang.value]
  return `${stopped} · ${words.value.updateSkipped}${why && !same ? ' · ' + why : ''}`
})
// That and why Fetch was passed over, with the code: on hover of the Fetch step and of the result line.
const skipTitle = computed(() => {
  const p = plan.value
  const code = p?.skipped?.update
  if (!p || !code) return undefined
  const cause = p.skippedDetail?.update
  return `${words.value.updateSkipped} · ${skippedUpdateWhy(p) ?? code} · ${words.value.code}: ${code}${cause ? ' · ' + cause : ''}`
})
const waitText = computed(() => {
  const p = plan.value
  const step = p?.steps[p.cursor]
  const name = step ? words.value[step] : '—'
  // No card left: the session closed and the server stops or goes on within seconds (the run is read again). An open
  // session no card shows is the lock line's (its kind and [세션 중단]), not this one.
  const ai = p?.conflictAi
  // the AI resolver is said first — it works on the server whichever tab is open, and when it
  // ended with the conflict left the run box says that it FAILED and why, instead of a wait that never ends.
  if (ai?.state === 'running') return words.value.waitAi.replace('{step}', name)
  // A user cancellation has its own status message.
  if (ai?.state === 'failed' && ai.code === 'cancelled') return words.value.waitAiStopped.replace('{step}', name)
  if (ai?.state === 'failed') return words.value.waitAiFailed.replace('{step}', name).replace('{why}', aiWhy(ai))
  if (!conflict.value) return words.value.waitClosed.replace('{step}', name)
  const left = openConflicts.value
  return (left == null ? words.value.waitConflict : words.value.waitConflictN.replace('{n}', String(left))).replace('{step}', name)
})
const openConflicts = computed(() => {
  const found = session.state.conflict
  if (!found || found.mergeId !== plan.value?.mergeId) return null
  return found.files.filter(f => !f.resolved).length
})
function aiWhy(ai: Readonly<GitConflictAi>): string {
  const w = words.value
  if (ai.code === 'conflict_supersede_invalid' && ai.lineCount) return w.aiWhyLines.replace('{n}', String(ai.lineCount))
  if (ai.code === 'conflict_side_dropped' || ai.code === 'conflict_supersede_invalid') return w.aiWhyDropped
  if (ai.code === 'conflict_markers_remain') return w.aiWhyMarkers
  if (ai.code === 'cancelled') return w.aiWhyCancelled
  return w.aiWhyEnded
}
// On hover: the server's code, the file, and the lines the refused resolution had lost.
const waitTitle = computed(() => {
  const ai = plan.value?.conflictAi
  if (ai?.state !== 'failed') return undefined
  return [`${words.value.code}: ${ai.code ?? '—'}`, ai.path, ...(ai.lines ?? [])].filter(Boolean).join('\n')
})
const rejectKind = computed(() => paused.value && plan.value?.steps[plan.value.cursor] === 'push' ? plan.value.pushReject?.kind ?? null : null)
const sameReject = computed(() => ['workflow', 'protected_branch', 'rule', 'large_file', 'other'].includes(rejectKind.value ?? ''))
const rejectLines = computed(() => rejectKind.value ? plan.value?.pushReject?.lines ?? [] : [])
const rejectLink = computed(() => rejectKind.value ? (plan.value?.pushReject?.links ?? []).find(l => l.startsWith('https://')) ?? null : null)
const rejectText = computed(() => {
  const kind = rejectKind.value
  const w = words.value
  if (!kind) return null
  if (kind === 'remote_ahead') return w.rejRemoteAhead
  if (kind === 'network') return w.rejNetwork
  if (kind === 'auth') return w.rejAuth
  return w.rejHead.replace('{why}', w['rej_' + kind])
})
const retryLabel = computed(() => {
  const w = words.value
  if (rejectKind.value) return rejectKind.value === 'remote_ahead' ? w.syncPush : sameReject.value ? w.pushAgain : w.retry
  return plan.value?.error === 'push_rejected' ? w.syncPush : plan.value?.error === 'merge_conflict' ? w.continue : w.retry
})
const resultText = computed(() => rejectText.value ?? stopReason(plan.value)?.[lang.value] ?? (plan.value?.error ? `${words.value.stopped} · ${plan.value.error}` : words.value.stopped))
// The stop line: the reason alone. Its hover has the whole sentence and the code.
const stopText = computed(() => {
  if (rejectKind.value) return rejectKind.value === 'auth' ? words.value.rejAuthStop : resultText.value
  return stopReason(plan.value)?.stop?.[lang.value] ?? resultText.value
})
const stopTitle = computed(() => {
  const p = plan.value
  return `${resultText.value}${p?.error ? ` · ${words.value.code}: ${p.error}${p.detail ? ' · ' + p.detail : ''}` : ''}`
})
const errorOpen = ref(false)
const stopFixes = computed<Fix[]>(() => rejectKind.value ? (rejectKind.value === 'auth' ? ['settings'] : []) : stopReason(plan.value)?.fixes || [])
// Uncommitted files already bring two text buttons (retry, commit and continue): the files button is an icon there, so
// the row stays on one line in a narrow panel.
const filesIcon = computed(() => plan.value?.error === 'uncommitted_changes' && stopFixes.value.includes('files'))
const textFixes = computed(() => filesIcon.value ? stopFixes.value.filter((fix) => fix !== 'files') : stopFixes.value)
// Fold a stopped run only beside a different conflict session. The merge ID decides, regardless of the error.
// A new run or a different session resets the toggle, even if one refresh swaps the sessions.
const foldable = computed(() => {
  const found = session.state.conflict
  return paused.value && !!found && found.mergeId !== plan.value?.mergeId
})
const unfolded = ref(false)
const folded = computed(() => foldable.value && !unfolded.value)
watch([() => plan.value?.jobId, () => session.state.conflict?.mergeId, foldable], () => { unfolded.value = false })
// ▸ and ▾ are two buttons in the two branches: the pressed one leaves the DOM, so focus goes to the one that replaces it
// and the same key folds or shows the run again.
const unfoldButton = ref<HTMLButtonElement | null>(null)
const foldButton = ref<HTMLButtonElement | null>(null)
async function setUnfolded(open: boolean) {
  unfolded.value = open
  await nextTick()
  ;(open ? foldButton : unfoldButton).value?.focus()
}
const foldedText = computed(() => `${resultTitle.value} · ${resultText.value}`)
function openLink() {
  if (rejectLink.value) window.open(rejectLink.value, '_blank', 'noopener,noreferrer')
}
type Rollback = { phase: 'loading' | 'ask' | 'busy' | 'failed' | 'done'; target: string; view?: MergeRollbackView; why?: string }
const rb = ref<Rollback | null>(null)
// The server cuts the listed commits at 200: say so, with how many leave the target in all, before [되돌리기] can be pressed.
const rollbackTruncatedText = computed(() => {
  const view = rb.value?.view
  if (!view) return ''
  const shown = String(view.commits.length)
  return view.aheadCount != null
    ? words.value.rbTruncated.replace('{shown}', shown).replace('{total}', String(view.aheadCount))
    : words.value.rbTruncatedNoTotal.replace('{shown}', shown)
})
function rollbackWhy(code: string | null | undefined, reason: string | null | undefined): string {
  const w = words.value
  return w['rb_' + (reason ?? '')] ?? w['rb_' + (code ?? '')] ?? reasonText(code) ?? ([code, reason].filter(Boolean).join(' · ') || w.stopped)
}
function rollbackFailure(error: unknown): string {
  const f = worktreeErrorOf(error)
  return rollbackWhy(f.network ? 'network' : f.code, f.details.reason)
}
async function openRollback() {
  if (rb.value?.phase === 'loading' || rb.value?.phase === 'busy') return
  const gid = wt.ticket()?.groupId
  const target = plan.value?.target ?? wt.state.mergeTarget ?? null
  rb.value = { phase: 'loading', target: target ?? '' }
  try {
    const view = await wt.previewRollback(target)
    if (wt.ticket()?.groupId !== gid) return
    rb.value = view.available && view.localTip
      ? { phase: 'ask', target: view.targetBranch || target || '', view }
      : { phase: 'failed', target: view.targetBranch || target || '', why: rollbackWhy(null, view.reason) }
  } catch (error) {
    if (wt.ticket()?.groupId === gid) rb.value = { phase: 'failed', target: target ?? '', why: rollbackFailure(error) }
  }
}
async function runRollback() {
  const cur = rb.value
  const tip = cur?.view?.localTip
  if (!cur || cur.phase !== 'ask' || !tip) return
  const gid = wt.ticket()?.groupId
  rb.value = { ...cur, phase: 'busy' }
  try {
    const result = await wt.rollbackMerge(cur.view?.targetBranch || null, tip)
    if (wt.ticket()?.groupId === gid) rb.value = { phase: 'done', target: result.targetBranch || cur.target }
  } catch (error) {
    if (wt.ticket()?.groupId === gid) rb.value = { phase: 'failed', target: cur.target, why: rollbackFailure(error) }
  }
}
// Per-source watch: a getter returning a fresh array fires on every execution poll (~2.5s) even when nothing
// changed, which closed the rollback preview / done line right after it opened.
watch([() => wt.ticket()?.groupId, () => plan.value?.jobId], () => { rb.value = null; errorOpen.value = false })
// The result of an individual update / merge / push, as the mockup's 「Just now · …」 line.
const noticeLines = computed(() => (['apply', 'push'] as const).flatMap(area => {
  const n = wt.state.notices[area]
  if (!n) return []
  // 「conflict — Resolve on the card above」 points at the conflict card: never said while no card is shown
  // (the open-session line above then says what is open and how to end it).
  if (n.code === 'merge_conflict' && !conflict.value) return []
  const params = n.params ?? {}
  const failedCode = n.code === 'failed' ? String(params.code ?? '') : ''
  const known = causeReason(failedCode, params.cause)?.[lang.value] ?? reasonText(failedCode) ?? (n.tone === 'error' ? reasonText(n.code) : null)
  const text = known ? (failedCode ? `${known} · ${failedCode}` : known) : t(`gui.git.worktree.notice.${n.code}`, { ...params })
  const tone = n.tone === 'error' ? 'error' : ['merge_conflict', 'queued', 'judgment_changed'].includes(n.code) ? 'warn' : 'ok'
  return [{ area, text, tone }]
}))
function stepClass(index: number): string {
  const p = plan.value
  if (!p) return ''
  if (index < p.cursor) return p.skipped?.[p.steps[index]] ? 'skip' : 'done'
  if (index === p.cursor) return paused.value || waiting.value ? 'bad' : running.value ? 'now' : ''
  return 'skip'
}
function letter(file: WorktreeFile): string {
  return file.staged ?? file.unstaged ?? (file.untracked || !file.inHead ? 'A' : 'M')
}
function runFix(fix: Fix) {
  if (fix === 'settings') emit('settings')
  else if (fix === 'station') emit('station')
  else emit('details', fix)
}
function toggleOpen(row: Row) { open.value = open.value === row ? null : row; branchOpen.value = false }
function pickTarget(name: string) { wt.setMergeTarget(name); branchOpen.value = false }
function selection(): WorktreeSelection { return excluded.value.length ? { paths: files.value.filter(f => !excluded.value.includes(f.path)).map(f => f.path) } : { all: true } }
function toggle(path: string) { excluded.value = excluded.value.includes(path) ? excluded.value.filter(p => p !== path) : [...excluded.value, path] }
function toggleAll() { excluded.value = selectedCount.value === files.value.length ? files.value.map(f => f.path) : [] }
function execute(resume: boolean) { void wt.execute(scope.value, selection(), resume) }
async function commitRemaining() {
  // Explicitly authorized additional commit; the interrupted plan is retained by the session.
  await wt.execute(scope.value, { all: true }, true, true)
}
function commitNow() { open.value = null; void wt.execute('commit', selection()) }
function mergeNow() {
  open.value = null
  wt.setPushAfterMerge(false); const s = wt.mergeSnapshot(); if (s) void wt.merge(s)
}
function pushNow() {
  open.value = null
  const s = wt.pushSnapshot(); if (s) void wt.pushResult(s)
}
watch(() => wt.ticket()?.groupId, () => { excluded.value = []; search.value = ''; filesOpen.value = false; open.value = null; branchOpen.value = false })
watch(() => wt.state.mergeTarget, () => { if (open.value === 'push') open.value = null })
</script>

<style scoped>
/* Values taken from the approved v16 mockup stylesheet (9cn8mjxm/v16) so the tab matches it. */
.gq { display:flex; flex-direction:column; gap:10px; font-size:var(--fg2-theme-fs-body, 12.5px); min-width:0; color:var(--fg2-theme-text, #eef5ff) }
:where(.gq) button { font:inherit }
.one { border:1px solid var(--fg2-theme-info-line, rgba(75,163,255,.45)); background:var(--fg2-theme-info-bg, rgba(75,163,255,.12)); border-radius:8px; display:flex; flex-direction:column }
.one.off { border-color:var(--fg2-theme-line, #16263b); background:transparent }
.gq-info { display:flex; flex-direction:column; gap:6px; padding:10px 12px; min-width:0 }
.gq-act { display:flex; flex-direction:column; gap:7px; padding:8px 9px; border-top:1px solid var(--fg2-theme-info-line, #2a4364); border-radius:0 0 7px 7px; background:var(--fg2-side, #0b1828); min-width:0 }
.one.off .gq-act { border-top-color:var(--fg2-theme-line, #16263b); background:transparent }
.gq-act .tb { height:28px }
.gq-right { display:flex; flex-wrap:wrap; justify-content:flex-end; align-items:center; gap:6px; margin-left:auto }
.gq-main { min-width:72px }
.gq-reason { font-size:var(--fg2-theme-fs-body, 13px); font-weight:600; line-height:20px; color:var(--fg2-theme-danger, #ff9dac); overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.mseg { display:flex; flex:none; border:1px solid var(--fg2-theme-line-strong, #2a3a52); border-radius:var(--fg2-theme-r, 6px); overflow:hidden }
.mseg button { border:0; border-right:1px solid var(--fg2-theme-line-strong, #2a3a52); background:transparent; color:var(--fg2-theme-muted, #8ea3bd); font-size:var(--fg2-theme-fs-sub, 11.5px); padding:0 7px; height:26px; white-space:nowrap; cursor:pointer }
.mseg button:last-child { border-right:0 }
.mseg button.on { background:var(--fg2-selected, #1d3a63); color:var(--fg2-theme-text, #fff); font-weight:700 }
.mseg button:disabled { cursor:not-allowed }
.big { display:inline-flex; align-items:center; justify-content:center; gap:5px; min-width:72px; height:28px; border-radius:var(--fg2-theme-r, 7px); border:1px solid var(--fg2-accent, #2f80ed); background:var(--fg2-accent, #2f80ed); color:var(--fg2-on-blue, #fff); cursor:pointer; margin-left:auto; padding:0 10px; font-size:var(--fg2-theme-fs-sub, 11.5px); font-weight:700 }
.big:disabled { opacity:.35; cursor:not-allowed }
.chain { display:flex; align-items:center; gap:6px; font-size:var(--fg2-theme-fs-sub, 11.5px); color:var(--fg2-theme-text-2, #b9c9db); flex-wrap:wrap }
.chain .st { display:inline-flex; align-items:center; gap:3px }
.chain .st b { color:var(--fg2-theme-text, #fff) }
.chain .st.done { color:var(--fg2-theme-ok, #5fe3b3) }
.chain .st.now { color:var(--fg2-theme-text, #fff); font-weight:700 }
.chain .st.bad { color:var(--fg2-theme-danger, #ffb3bf); font-weight:700 }
.chain .st.skip { color:var(--fg2-theme-muted, #7589a3) }
.chain .st.skip b { color:inherit }
.chain .ar { flex:0 1 14px; min-width:5px; height:1px; background:var(--fg2-theme-line-strong, #3b5474) }
.bar { display:flex; align-items:center; gap:6px; flex-wrap:wrap }
.inp { flex:1; height:26px; border:1px solid var(--fg2-field-line, #2a3a52); border-radius:var(--fg2-theme-r, 6px); background:var(--fg2-field, #0d1726); color:var(--fg2-theme-text, #eef5ff); padding:0 8px; font:inherit; font-size:12px; min-width:0 }
textarea.inp { height:auto; min-height:72px; padding:5px 8px; line-height:1.5; resize:vertical }
.inp::placeholder { color:var(--fg2-theme-muted, #6f839d) }
.cnt { font-size:11px; color:var(--fg2-theme-muted, #8ea3bd); white-space:nowrap }
.list { max-height:192px; overflow:auto; border:1px solid var(--fg2-theme-line, #1b2b42); border-radius:var(--fg2-theme-r, 6px); background:var(--fg2-field, #08111d) }
.li { display:flex; align-items:center; gap:8px; width:100%; height:24px; padding:0 8px; font-size:var(--fg2-theme-fs-sub, 11.5px); border:0; border-bottom:1px solid var(--fg2-theme-line, #121f31); background:transparent; cursor:pointer; color:var(--fg2-theme-text, #cfdced); text-align:left }
.li:hover { background:var(--fg2-hover, #111f33) }
.li.sel { background:var(--fg2-selected, rgba(75,163,255,.14)); color:var(--fg2-theme-text, #fff) }
.li:disabled { opacity:.4; cursor:not-allowed }
.li.gq-all { border:0 }
.li .t { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.li .r { font-size:var(--fg2-theme-fs-xs, 10.5px); color:var(--fg2-theme-muted, #6f839d) }
.li input { margin:0; accent-color:var(--fg2-accent, #2f80ed) }
.fl { width:12px; font-weight:800; font-size:var(--fg2-theme-fs-xs, 10.5px); text-align:center }
.lM { color:#ffc072 } .lA { color:#22c98c } .lD { color:#ff96a6 }
.gq-diff { display:inline-grid; place-items:center; border:0; background:transparent; color:var(--fg2-theme-muted, #6f839d); padding:0; cursor:pointer }
.gq-diff:hover { color:var(--fg2-theme-text, #fff) }
.pick { display:flex; align-items:center; gap:6px; height:26px; padding:0 8px; border:1px solid var(--fg2-field-line, #2a3a52); border-radius:var(--fg2-theme-r, 6px); background:var(--fg2-field, #0d1726); color:var(--fg2-theme-text, #eef5ff); cursor:pointer; flex:1; min-width:0; font-size:12px; text-align:left }
.pick span { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.why { font-size:var(--fg2-theme-fs-sub, 11.5px); color:var(--fg2-theme-warn, #ffc072); padding:2px; flex:1; min-width:140px }
.tb { display:inline-flex; align-items:center; justify-content:center; gap:4px; height:24px; padding:0 9px; border-radius:var(--fg2-theme-r, 6px); border:1px solid var(--fg2-accent, #2f80ed); background:var(--fg2-accent, #2f80ed); color:var(--fg2-on-blue, #fff); font-size:var(--fg2-theme-fs-sub, 11.5px); font-weight:700; cursor:pointer; white-space:nowrap; flex:none }
.tb.gq-ghost { background:var(--fg2-btn, #15253b); border-color:var(--fg2-theme-line-strong, #2a3a52); color:var(--fg2-theme-text-2, #d6e3f2); font-weight:600 }
.tb:disabled { opacity:.35; cursor:not-allowed }
.res { font-size:var(--fg2-theme-fs-sub, 11.5px); display:flex; align-items:center; gap:5px }
.tb.gq-danger { background:var(--fg2-theme-danger, #c43b3b); border-color:var(--fg2-theme-danger, #c43b3b) }
.gq-session .why { color:var(--fg2-theme-text-2, #b9c9db) }
/* Keep the previous run on a single muted line. */
.gq-past { flex-wrap:nowrap; padding:2px 4px; border:1px var(--fg2-theme-solid, dashed) var(--fg2-theme-line-strong, #2a3a55); border-radius:var(--fg2-theme-r, 7px) }
.gq-past .why { color:var(--fg2-theme-muted, #8fa3bf); min-width:0; white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
/* The open session's way out reads like the rest of the panel: thin text, no filled button. */
.gq-link { height:24px; padding:0 4px; border:0; background:transparent; color:var(--fg2-accent, #7cc0ff); font-size:var(--fg2-theme-fs-sub, 11.5px); font-weight:400; cursor:pointer; white-space:nowrap; flex:none }
.gq-link:hover { color:var(--fg2-theme-text, #fff); text-decoration:underline }
.gq-link.gq-danger { color:var(--fg2-theme-danger, #ff96a6) }
.gq-link:disabled { opacity:.35; cursor:not-allowed; text-decoration:none }
.gq-refused { font-size:var(--fg2-theme-fs-sub, 11.5px); color:var(--fg2-theme-danger, #ff96a6); padding:0 2px; word-break:break-word }
.gq-rejnote { margin:0; font-size:var(--fg2-theme-fs-sub, 11.5px); color:var(--fg2-theme-warn, #ffc072); padding:0 2px }
/* The error window: only the server's lines scroll. */
.gq-err-title { margin:0; padding:12px 14px 8px; font-size:var(--fg2-theme-fs-body, 13px); font-weight:700; color:var(--fg2-theme-danger, #ff9dac); overflow-wrap:anywhere }
.gq-err { display:flex; flex-direction:column; gap:8px; margin:0 -10px; padding-bottom:8px }
.gq-rejlines { max-height:50vh; overflow:auto; padding:9px 10px; border-radius:var(--fg2-theme-r, 6px); background:var(--fg2-field, #07111e); color:var(--fg2-theme-text-2, #c6d5e6); font-family:ui-monospace, Menlo, Consolas, monospace; font-size:var(--fg2-theme-fs-sub, 11.5px); line-height:1.55; overflow-wrap:anywhere }
.gq-rejlines p { margin:0 0 4px }
.gq-err-acts { display:flex; flex-wrap:wrap; gap:6px; padding:8px 14px 12px }
.gq-err-copy { margin-left:auto }
.gq-rb { display:flex; flex-direction:column; gap:5px; border:1px solid var(--fg2-theme-line-strong, #2a3a52); border-radius:var(--fg2-theme-r, 6px); background:var(--fg2-field, #0d1726); padding:7px 9px; font-size:var(--fg2-theme-fs-sub, 11.5px); color:var(--fg2-theme-text, #cfdced) }
.gq-rb ul { margin:0; padding-left:16px; max-height:150px; overflow:auto }
.gq-rb code { color:var(--fg2-accent, #7cc0ff) }
.gq-rb .rbh { color:var(--fg2-theme-muted, #8ea3bd); margin-top:2px }
.gq-rb .rbwarn { color:var(--fg2-theme-warn, #ffd27a); border:1px solid var(--fg2-theme-warn-line, #6b5426); border-radius:var(--fg2-theme-r, 4px); background:var(--fg2-theme-warn-bg, #2a2110); padding:4px 6px }
.res.left { color:var(--fg2-theme-warn, #ffc072) }
.ad { flex:1; min-width:0; font-size:var(--fg2-theme-fs-sub, 11.5px); color:var(--fg2-theme-text-2, #b9c9db); white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
.ad em { font-style:normal; color:var(--fg2-theme-text, #fff); font-weight:700 }
.ad i { font-style:normal; color:var(--fg2-theme-warn, #ffc072) }
.acts { display:flex; flex-direction:column; gap:6px }
.act { border:1px solid var(--fg2-theme-line, #22344d); border-radius:8px; background:var(--fg2-side, #0a1422); padding:7px 9px }
.act.off { background:transparent; border-color:var(--fg2-theme-line, #16263b) }
.atop { display:flex; align-items:center; gap:9px; min-height:28px }
.aico { display:grid; place-items:center; width:22px; color:var(--fg2-accent, #7cc0ff); flex:none }
.act.off .aico { color:var(--fg2-theme-muted, #4a5d77) }
.atop b { width:66px; flex:none; font-size:13px }
.act.off .atop b { color:var(--fg2-theme-muted, #5d708a) }
.act.off .ad { color:var(--fg2-theme-muted, #5d708a) }
.ib { display:inline-grid; place-items:center; width:28px; height:28px; border-radius:var(--fg2-theme-r, 6px); border:1px solid var(--fg2-theme-line-strong, #2a3a52); background:var(--fg2-btn, #15253b); color:var(--fg2-theme-text-2, #d6e3f2); cursor:pointer; flex:none; padding:0 }
.ib:hover { border-color:var(--fg2-accent, #4ba3ff) }
.ib:disabled { opacity:.35; cursor:not-allowed; border-color:var(--fg2-theme-line-strong, #2a3a52) }
.ib.pri { background:var(--fg2-accent, #2f80ed); border-color:var(--fg2-accent, #2f80ed); color:var(--fg2-on-blue, #fff) }
.ib.gh2 { background:transparent }
.ib.sm { width:24px; height:24px }
.sub { margin-top:7px; display:flex; flex-direction:column; gap:6px }
.spin { animation:gq-spin 1s linear infinite; display:inline-flex }
@keyframes gq-spin { to { transform:rotate(360deg) } }
.gq-last { min-height:16px; display:flex; flex-direction:column; gap:2px }
.gq-notice { margin:0; font-size:var(--fg2-theme-fs-sub, 11.5px); color:var(--fg2-theme-muted, #6f839d); min-height:16px; padding:0 2px }
.gq-notice b { color:var(--fg2-theme-text-2, #b9c9db); font-weight:600 }
.gq-notice.is-warn b { color:var(--fg2-theme-warn, #ffc072) }
.gq-notice.is-error b { color:var(--fg2-theme-danger, #ff96a6) }
/* (phones, tablets): 44px only on inputs; buttons 32px (segments 30px) with a 44px ::after; file rows 34px. */
html[data-device]:not([data-device='desktop']) .inp,
html[data-device]:not([data-device='desktop']) .pick { min-height:44px; font-size:16px }
html[data-device]:not([data-device='desktop']) .li { min-height:34px }
html[data-device]:not([data-device='desktop']) .gq-act,
html[data-device]:not([data-device='desktop']) .gq-right,
html[data-device]:not([data-device='desktop']) .gq-err-acts,
html[data-device]:not([data-device='desktop']) .bar,
html[data-device]:not([data-device='desktop']) .sub { gap:12px }
html[data-device]:not([data-device='desktop']) .sub { margin-top:12px }
html[data-device]:not([data-device='desktop']) .mseg { overflow:visible }
html[data-device]:not([data-device='desktop']) .mseg button { position:relative; height:30px; min-width:44px }
html[data-device]:not([data-device='desktop']) .mseg button:first-child { border-radius:5px 0 0 5px }
html[data-device]:not([data-device='desktop']) .mseg button:last-child { border-radius:0 5px 5px 0 }
html[data-device]:not([data-device='desktop']) .mseg button::after { content:''; position:absolute; inset:-7px -1px -7px 0 }
html[data-device]:not([data-device='desktop']) .mseg button:last-child::after { inset:-7px 0 }
html[data-device]:not([data-device='desktop']) .big,
html[data-device]:not([data-device='desktop']) .tb,
html[data-device]:not([data-device='desktop']) .gq-err-acts .ui-btn,
html[data-device]:not([data-device='desktop']) .gq-link { position:relative; height:32px }
html[data-device]:not([data-device='desktop']) .tb { min-width:44px }
html[data-device]:not([data-device='desktop']) .gq-link { min-width:32px }
html[data-device]:not([data-device='desktop']) .ib,
html[data-device]:not([data-device='desktop']) .ib.sm { position:relative; width:32px; height:32px }
html[data-device]:not([data-device='desktop']) .big::after,
html[data-device]:not([data-device='desktop']) .tb::after,
html[data-device]:not([data-device='desktop']) .gq-err-acts .ui-btn::after,
html[data-device]:not([data-device='desktop']) .gq-link::after,
html[data-device]:not([data-device='desktop']) .ib::after { content:''; position:absolute; top:50%; left:50%; width:max(100%, 44px); height:max(100%, 44px); transform:translate(-50%, -50%) }
/* The diff button in a file row: 28px wide and as high as the row inside its bottom border (34 − 1 = 33px, stretched);
   the area is 44px wide and as high, so it never reaches the row above or below. */
html[data-device]:not([data-device='desktop']) .gq-diff { position:relative; align-self:stretch; min-width:28px }
html[data-device]:not([data-device='desktop']) .gq-diff::after { content:''; position:absolute; inset:0 -8px }
</style>
