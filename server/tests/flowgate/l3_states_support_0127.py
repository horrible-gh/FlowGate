"""0010-L 5.6: literal SP expectations, T1/T2/T3, seven paths plus two AI identities.

Graph persistence and provider/approval endpoints are controlled fixtures. The
binder, manual-stage guards, duplicate judgement, review driver, approval CAS,
legacy review policy and bounded retry policy are the production functions.
Never derive expected counts from the function being tested.
"""
import copy
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from l3verify_support_0127 import (l3, kind, FLOW, PROJECT, USER, PATHS, documents, contacts,
    flow_guard, emit, unchanged)
from flowgate.flow.card.document_edit.rules import boundary
from flowgate.flow.card.settings.stages import manual, assignment as sa
from flowgate.flow.card.settings.review import assigned as ar
from flowgate.flow.card.settings.review import stage as review
from flowgate.flow.card.settings.runtime import run_reads, run_steps, auto_approval, question_reads
from flowgate.flow.graph.engine.run import result_binder as binder
from flowgate.flow.graph.ports import card_settings_ports


# ID, configuration, new review assignments, review starts, approvals, result starts, B-1
SP=[
 ('SP-0',{'active':False},0,0,0,0,0),
 ('SP-0-owner',{'graph_owned':False},0,0,0,0,0),
 ('SP-0-stop',{'refused':True},0,0,0,0,0),
 ('SP-1',{'node_status':'done'},0,0,0,0,0),
 ('SP-2a',{'actor':'ai'},1,1,0,0,0),
 ('SP-2b-setup',{'actor':'wait_setup'},1,0,0,0,0),
 ('SP-2b-unavailable',{'actor':'wait_unavailable'},1,0,0,0,0),
 ('SP-2c',{'actor':'no_review'},1,0,1,0,0),
 ('SP-2d',{'actor':'unknown'},1,0,0,0,0),
 ('SP-2e',{'actor':'wait_setup','reason':'setting_unreadable'},1,0,0,0,1),
 ('SP-3',{'existing':True,'loop':True,'actor':'ai','old_basis':True},0,0,0,0,0),
 ('SP-4',{'existing':True,'actor':'no_review'},0,0,1,0,0),
 ('SP-4-done',{'existing':True,'actor':'no_review','judged':True,'doc_status':'approved'},0,0,0,0,0),
 ('SP-4-approval-recovery',{'existing':True,'actor':'no_review','judged':True},0,0,1,0,0),
 ('SP-5',{'doc_status':'approved'},0,0,0,0,0),
 ('SP-6',{'stage_actor':'ai','stage_state':'done'},0,0,0,0,0),
 ('SP-7-setup',{'stage_actor':'wait_setup'},0,0,0,0,1),
 ('SP-7-unavailable',{'stage_actor':'wait_unavailable'},0,0,0,0,1),
 ('SP-7-failed',{'stage_state':'failed'},0,0,0,0,1),
 ('SP-8-instruction',{'required':'instruction_not_approved'},0,0,0,0,1),
 ('SP-8-question',{'questions':True},0,0,0,0,0),
 ('SP-8-old',{'attempt_current':False},0,0,0,0,0),
 ('SP-9a-review',{'legacy':True,'doc_status':'rejected','review_count':1},0,0,0,0,0),
 ('SP-9a-approve',{'legacy':True,'doc_status':'rejected','review_count':0},0,0,1,0,0),
 ('SP-9a-assigned',{'doc_status':'rejected','actor':'ai'},1,1,0,0,0),
 ('SP-10-ai',{'legacy':True,'uses_ai':True,'review_count':0},0,0,0,0,0),
 ('SP-10-no-result',{'legacy':True,'card':'R'},0,0,0,0,0),
 ('SP-10-stopped',{'legacy':True,'stage_open':False},0,0,0,0,0),
 ('SP-11',{'legacy':True,'review_count':1},0,1,0,0,0),
 ('SP-11-no-ai',{'legacy':True,'review_count':1,'reviewer':False},0,0,0,0,0),
 ('SP-11-loop',{'legacy':True,'review_count':1,'loop':True},0,0,0,0,0),
 ('SP-11-judged',{'legacy':True,'review_count':1,'judged':True},0,0,0,0,0),
 ('SP-12-run',{'legacy':True,'card':'T','review_count':0},0,0,1,0,0),
 ('SP-12-test',{'legacy':True,'card':'TS','review_count':0},0,0,1,0,0),
 ('SP-12-plan',{'legacy':True,'card':'WP','review_count':0},0,0,1,0,0),
 ('SP-12-plan-denied',{'legacy':True,'card':'WP','review_count':0,'approval_allowed':False},0,0,0,0,1),
 ('SP-13a',{'instruction':True,'actor':'ai'},1,1,0,0,0),
 ('SP-13b-setup',{'instruction':True,'actor':'wait_setup'},1,0,0,0,0),
 ('SP-13b-unavailable',{'instruction':True,'actor':'wait_unavailable'},1,0,0,0,0),
 ('SP-13c',{'instruction':True,'actor':'no_review'},1,0,1,1,0),
 ('SP-13d',{'instruction':True,'existing':True,'actor':'no_review'},0,0,1,1,0),
 ('SP-13e',{'instruction':True,'actor':'wait_setup','reason':'setting_unreadable'},1,0,0,0,1),
 ('SP-14-legacy',{'instruction':True,'legacy':True},0,0,0,0,0),
 ('SP-14-ai',{'instruction':True,'stage_actor':'ai'},0,0,0,0,0),
 ('SP-14-failed',{'instruction':True,'stage_state':'failed'},0,0,0,0,0),
 ('SP-14-invalidated',{'instruction':True,'invalidated':True},0,0,0,0,0),
]


class AssignmentRows:
    INTENT_APPROVAL='approval'
    INTENT_EXECUTION='execution'
    def __init__(self): self.rows={}
    def read(self,attempt,stage,seq): return self.rows.get((stage,seq))
    def latest(self,attempt,stage):
        rows=[a for (s,n),a in self.rows.items() if s==stage]
        return max(rows,key=lambda a:a['seq']) if rows else None
    def for_node(self,*a): return list(self.rows.values())
    def update_state(self,attempt,stage,seq,previous,state,**kw):
        row=self.read(attempt,stage,seq)
        if row is None or row['stage_state']!=previous:return False
        row.update(stage_state=state,**kw)
        return True
    def set_intent(self,attempt,stage,seq,kind,exec_id=None):
        self.read(attempt,stage,seq).update(intent_kind=kind,intent_exec_id=exec_id)
    def ledger_exec_for(self,*a): return None


class Probe:
    def __init__(self,h,mp,config):
        self.h,self.mp,self.c=h,mp,config
        self.assignments,self.reviews,self.approvals,self.results,self.waits=[],[],[],[],[]
        self.trigger=[]
        self.rows=AssignmentRows()
        self.stage=sa.INSTRUCTION if config.get('instruction') else sa.RESULT
        self.review_stage=sa.INSTRUCTION_REVIEW if config.get('instruction') else sa.RESULT_REVIEW
        self.run={'run_id':'l3verify-graph-run','group_id':FLOW,'started_by':USER}
        self.node={'node_key':h.node['node_key'],'node_type':'document','doc_type':config.get('card','T')}
        self.row={'node_key':h.node['node_key'],'status':config.get('node_status','open' if config.get('instruction') else 'review'),
            'stage':self.stage,'instruction_doc_id':h.doc_id if config.get('instruction') else None,
            'result_doc_id':None if config.get('instruction') else h.doc_id}
        self.attempt='l3verify-attempt'
        self.rows.rows[(self.stage,0)]={'attempt_id':self.attempt,'stage':self.stage,'seq':0,
            'actor':config.get('stage_actor','person'),'stage_state':config.get('stage_state','active'),
            'run_id':self.run['run_id'],'node_key':self.node['node_key'],'reused_doc_id':h.doc_id}
        if config.get('existing'):
            a=self.new_assignment(FLOW,self.run,self.node,self.attempt,self.review_stage,1,
                author='person',basis={'doc_id':h.doc_id,'revision_no':7 if config.get('old_basis') else 8,'rejection_count':0})
            if config.get('loop'): a['intent_kind']='execution'
            if config.get('judged'): a.update(verdict='auto_approved',stage_state='done')
            self.assignments.clear()
        h.graph={'run':self.run,'node':self.row,'assignments':self.rows.rows,'waits':self.waits}
        self.wire()

    def new_assignment(self,flow,run,node,attempt,stage,seq,*,author,basis,**kw):
        a={'attempt_id':attempt,'run_id':run['run_id'],'node_key':node['node_key'],'stage':stage,'seq':seq,
           'actor':self.c.get('actor','ai'),'actor_reason':self.c.get('reason'),'source':'store_error',
           'stage_state':'waiting' if self.c.get('actor','ai').startswith('wait') else 'active',
           'author':author,'basis_doc_id':basis['doc_id'],'basis_revision_no':basis['revision_no'],
           'basis_rejection_count':basis['rejection_count'],'provider_id':'l3verify-reviewer',
           'review_rounds':1,'rework_provider_id':None,'cause':'l3verify-unavailable'}
        self.rows.rows[(stage,seq)]=a
        self.assignments.append(a)
        return a

    @contextmanager
    def hold(self,*a,**kw): yield self.c.get('stage_open',True)

    def wire(self):
        p,c,h=self.mp,self.c,self.h
        for module in (sa,ar,manual): p.setattr(module,'store',self.rows)
        p.setattr(sa,'enabled',lambda:True)
        p.setattr(sa,'is_legacy_attempt',lambda a:c.get('legacy',False))
        p.setattr(sa,'start_stage',self.new_assignment)
        p.setattr(sa,'stage_plan',lambda a:{'instruction_type':h.kind if c.get('instruction') else None,'result_type':'NR'})
        for _module in (run_reads, auto_approval, question_reads):
            p.setattr(_module,'active_run',lambda f:self.run if c.get('active',True) else None)
        p.setattr(run_steps,'run_by_id',lambda r:self.run)
        for _module in (run_reads, run_steps):
            p.setattr(_module,'node_run',lambda *a:self.row)
        for _module in (run_reads, question_reads):
            p.setattr(_module,'node_runs',lambda *a:[self.row])
        p.setattr(run_steps,'run_node_row',lambda *a:self.node)
        p.setattr(run_reads,'node_of_key',lambda *a:self.node)
        p.setattr(run_steps,'open_row',lambda *a:self.row if self.row['status']=='open' else None)
        attempt_reads=[0]
        def current_attempt(*a):
            attempt_reads[0]+=1
            # The contact captured the original attempt; the deferred job sees its replacement.
            return self.attempt if c.get('attempt_current',True) or attempt_reads[0]==1 else 'l3verify-replaced'
        for _module in (run_reads, run_steps, auto_approval, question_reads):
            p.setattr(_module,'active_attempt_id',current_attempt)
        p.setattr(run_reads,'person_stage_open',lambda *a:c.get('stage_open',True))
        p.setattr(run_reads,'person_hold',self.hold)
        p.setattr(run_reads,'explicit_request',self.hold)
        for _module in (run_steps, auto_approval):
            p.setattr(_module,'document_row',documents.get_by_id)
        for _module in (run_steps, question_reads):
            p.setattr(_module,'load_context',lambda *a:None)
        p.setattr(run_steps,'open_questions',lambda *a:c.get('questions',False))
        p.setattr(run_reads,'invalidated_documents',lambda *a:{h.doc_id} if c.get('invalidated') else set())
        p.setattr(run_steps,'taken_judged',lambda *a:False)
        p.setattr(run_steps,'loop_of_assignment',lambda *a:{'current_stage':'review'} if c.get('loop') or self.reviews else None)
        p.setattr(run_reads,'settle_graph_run',lambda *a:None)
        p.setattr(run_reads,'run_issuer',lambda *a:USER)
        for _module in (run_reads, run_steps, question_reads):
            p.setattr(_module,'project_of',lambda *a:PROJECT)
        p.setattr(auto_approval,'default_reviewer',lambda *a:'l3verify-reviewer' if c.get('reviewer',True) else None)
        p.setattr(run_reads,'review_loop_active',lambda *a:c.get('loop',False) or bool(self.reviews))
        p.setattr(run_reads,'submission_judged',lambda *a:c.get('judged',False))
        p.setattr(auto_approval,'approval_wait_rows',lambda *a:list(self.waits))
        p.setattr(auto_approval,'record_submission_wait',self.record_wait)
        p.setattr(run_steps,'set_dispatch_error',lambda r,k,e:self.row.update(dispatch_error_code=e))
        p.setattr(run_steps,'clear_dispatch_error',lambda *a:None)
        p.setattr(auto_approval,'approve',self.approve)
        p.setattr(review,'approve_instruction',self.approve_instruction)
        p.setattr(run_reads,'start_result_stage',self.start_result)
        p.setattr(auto_approval,'start_review_loop',lambda *a,**kw:self.reviews.append({'args':a,'kwargs':kw}))
        p.setattr(review.repository,'available',lambda:True)
        p.setattr(review.repository,'values',lambda *a:{'review_count':c.get('review_count',1),
                                                      'review_ai':'l3verify-reviewer' if c.get('reviewer',True) else None})
        p.setattr(review.settings,'uses_ai',lambda *a:c.get('uses_ai',False))
        p.setattr(review.completion_records,'document',documents.get_by_id)
        p.setattr(manual,'required_result',lambda *a:c.get('required',manual.OK))
        p.setattr(manual,'required_instruction',lambda *a:h.doc_id)
        # External execution-intent storage is a fixture; drive/duplicate/CAS are real.
        p.setattr(ar,'ensure_intent_locked',self.intent)
        p.setattr(binder.run_store,'active_run',lambda *a:self.run if c.get('active',True) else None)
        p.setattr(binder,'read_ownership',lambda *a:SimpleNamespace(state='graph' if c.get('graph_owned',True) else 'legacy'))
        from flowgate.flow.graph.ports import graph_execution_hooks
        p.setattr(graph_execution_hooks,'call',lambda *a:c.get('refused',False))
        p.setattr(binder,'load_context',lambda run,project,actor,jobs:SimpleNamespace(
            flow_id=FLOW,run_id=self.run['run_id'],run=self.run,node_rows={self.node['node_key']:self.node},jobs=jobs))
        p.setattr(binder.run_store,'node_runs',lambda *a:[self.row])
        p.setattr(binder.run_store,'node_run_by_result',lambda r,d:self.row if self.row.get('result_doc_id')==d else None)
        p.setattr(card_settings_ports,'person_result',review.person_result)
        original_instruction=manual.instruction_saved
        def instruction(*a):
            self.trigger.append('registered' if a[-1] else 'content_saved')
            return original_instruction(*a)
        p.setattr(card_settings_ports,'instruction_saved',instruction)
        for name in ('resolve','apply_decision','settle_run'):
            p.setattr(binder,name,lambda *a,**kw:pytest.fail('inbox_edited must not create a node event'))

    def intent(self,flow,run,node,a,doc,mode,after,ctx=None):
        if a.get('intent_kind'):return a
        if a['actor']=='ai':
            a['intent_kind']='execution'
            after.append(lambda:self.reviews.append({'stage':a['stage'],'rework_provider_id':None}))
        elif a['actor']=='no_review': a['intent_kind']='approval'
        return a

    def record_wait(self,flow,key,doc,reason,submission,**kw):
        self.waits.append({'reason':reason,'submission_mark':submission,'stage':kw.get('stage','result')})

    def approve(self,flow,doc,issuer,authority,**kw):
        if not self.c.get('approval_allowed',True):
            assert authority is None, 'PLAN requires issuer permission'
            self.waits.append({'reason':'issuer_lacks_approve'})
            return False
        if 'expected_revision' in kw:
            assert kw['expected_revision']==documents.get_by_id(doc)['revision_no']
        self.approvals.append({'doc':doc,'authority':authority})
        documents.update(doc,{'doc_review_status':'approved'})
        self.row.update(status='done',successor_open=True)
        return True

    def approve_instruction(self,flow,node,doc,issuer,**kw):
        assert kw['expected_revision']==documents.get_by_id(doc)['revision_no']
        self.approvals.append({'doc':doc,'instruction':True})
        documents.update(doc,{'doc_review_status':'approved'})
        return True

    def start_result(self,*a,**kw):
        self.results.append(a)
        self.row['stage']='result'

    def counts(self):
        return [len(x) for x in (self.assignments,self.reviews,self.approvals,self.results,self.waits)]


def check_sp_state(l3,monkeypatch,via,kind,scenario):
    name,config,*expected=scenario
    documents.update(l3.doc_id,{'doc_review_status':config.get('doc_status','revised')})
    probe=Probe(l3,monkeypatch,config)
    times={}
    before=l3.observe()
    original=boundary.enter
    def saved(*a,**kw):
        result=original(*a,**kw)
        times.setdefault('T1',l3.observe())
        return result
    monkeypatch.setattr(boundary,'enter',saved)
    def contact(flow,doc,revision,token):
        l3.events.append(('graph',(flow,doc,revision,token)))
        times['T2']=l3.observe()
        assert probe.approvals==[] and probe.results==[]
        binder.on_document_event(binder.EDITED,flow,{'doc_id':doc,'revision_no':revision,'token_id':token})
        times['T3']=l3.observe()
    monkeypatch.setattr(contacts.v01_contact,'after_inbox_edited',contact)
    result=l3.request(via)
    assert result[0]==200,result
    assert set(times)=={'T1','T2','T3'}
    assert times['T1']['O2']['revision_no']==8
    for field in ('status','doc_review_status','owner_id'):
        assert times['T1']['O2'][field]==before['O2'][field]
        assert times['T2']['O2'][field]==times['T1']['O2'][field]
    assert times['T1']['O6']==before['O6']
    assert probe.counts()==expected,(name,via,probe.counts(),expected,[r.getMessage() for r in l3.caplog.records])
    if expected[2]:
        assert times['T3']['O2']['doc_review_status']=='approved'
    else:
        assert times['T3']['O2']['doc_review_status']==times['T2']['O2']['doc_review_status']
    assert all(a['author']=='person' for a in probe.assignments)
    actual_author=run_steps.written_by(l3.doc_id)['author']
    expected_author='unknown' if via.startswith('C-') else 'ai' if via.endswith('-ai') else 'person'
    assert actual_author==expected_author,(via,actual_author)
    assert len(times['T1']['O4'])==len(times['T1']['O5'])==1
    if config.get('instruction') and not config.get('refused'):
        assert probe.trigger==['registered' if via.startswith('A-') else 'content_saved']
    if name=='SP-13b-unavailable':
        assert probe.row['dispatch_error_code']=='ai_unavailable:l3verify-unavailable'
    if not expected[2]:
        assert not probe.row.get('successor_open')
    emit(l3,'SP',{'path':via,'scenario':name,'input':config,'expected':expected,'actual':probe.counts(),
        'T0':before['O2']['doc_review_status'],'times':{t:{'O2':o['O2'],'O6':str(o['O6']),'O9':o['O9']} for t,o in times.items()}})


