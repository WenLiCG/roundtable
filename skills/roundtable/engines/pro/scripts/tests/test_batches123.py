"""Offline gates for batches 1–3, no model calls."""
import os
from test_debate import Base
from mad import common, judge, tasks, check, coverage

class Reliability(Base):
    def prepared(self, name='test-103'):
        run=self.new_run(name=name)
        self.prep(run)
        return run

    def test_partial_coverage_reuse_and_preference(self):
        run=self.prepared(); p=os.path.join(run,'ledger.md')
        text=common.read(p).replace('## 一致类型','- K2 (主持补充) | second | 事实 | 关键度 高 | 支持 E2 | 反对 无 | 状态 稳固\n- K9 | choose | 偏好 | 关键度 高\n\n## 一致类型')
        self.write(p,text); judge.cmd_judge_input(run,sources=['E1'])
        cov=self.run_json(run)['judge_input']['coverage']
        self.assertTrue(cov['K1']['complete']); self.assertFalse(cov['K2']['complete']); self.assertNotIn('K9',cov)
        self.write(p,text.replace('second | 事实 | 关键度 高 | 支持 E2','second | 事实 | 关键度 高 | 支持 E1'))
        judge.cmd_judge_input(run,sources=['E1'])
        self.assertTrue(all(c['complete'] for c in self.run_json(run)['judge_input']['coverage'].values()))

    def test_empty_unrelated_and_opposition_coverage(self):
        run=self.prepared(); p=os.path.join(run,'ledger.md')
        self.write(p,common.read(p).replace('反对 无','反对 E2'))
        judge.cmd_judge_input(run,sources=['E1'])
        self.assertEqual(self.run_json(run)['judge_input']['coverage']['K1']['missing'],['E2'])
        source=os.path.join(run,'judge-input/sources/src-01.txt'); led=common.read(os.path.join(run,'judge-input/ledger.md'))
        for body in ('','unrelated'):
            self.write(source,'来源快照 · 对应台账 E1\n定位摘录：alpha beta gamma\n\n'+body)
            self.assertFalse(coverage.coverage(run,led)['K1']['covered'])

    def test_counter_snapshot_without_support_preserves_refutation(self):
        run = self.prepared()
        path = os.path.join(run, 'ledger.md')
        text = common.read(path).replace('支持 K1', '反对 K1').replace('等级 A', '等级 D')
        text = text.replace('等级 D', '等级 A', 1).replace('支持 E1,E2,E3 | 反对 无', '支持 无 | 反对 E1')
        self.write(path, text.replace('状态 稳固', '状态 推翻'))
        judge.cmd_judge_input(run, sources=['E1'])
        def refuted(data):
            data['claims'][0].update(support='无', counter='强于支持', universal_counterexample=True, label='推翻')
        self.assertEqual(self.do_judge(run, patch=refuted)[0], 0)
        verdict = judge.compute_verdict(run, self.run_json(run))
        self.assertEqual(verdict['claims'][0]['computed'], '推翻')
        self.assertFalse([msg for level, msg in judge.scan_judge_input(run, self.run_json(run), False)
                          if level in ('WARN', 'FAIL')])

    def test_partial_refutation_requires_a_cited_counter_snapshot(self):
        for i, (cited, universal) in enumerate([(['E3'], False), (['E1', 'E3'], True), ([], False)]):
            with self.subTest(cited=cited, universal=universal):
                run = self.prepared(f'uncited-{i}')
                path = os.path.join(run, 'ledger.md')
                ledger = common.read(path).replace('支持 K1', '反对 K1').replace('反对 K1', '支持 K1', 1)
                self.write(path, ledger.replace('支持 E1,E2,E3 | 反对 无', '支持 E1 | 反对 E2,E3'))
                judge.cmd_judge_input(run, sources=['E1', 'E2'])

                def assess(data):
                    data['claims'][0].update(evidence=cited, universal_counterexample=universal)

                counter = '弱于支持' if universal else '强于支持'
                self.assertEqual(self.do_judge(run, support='强', counter=counter, patch=assess)[0], 0)
                verdict = judge.compute_verdict(run, self.run_json(run))
                row = verdict['material_coverage']['K1']
                self.assertEqual(row['covered'], ['E1', 'E2'])
                self.assertEqual(row['missing'], ['E3'])
                self.assertEqual(verdict['claims'][0]['computed'], '未核验')
                self.assertEqual(verdict['status_max'], '无法形成可靠结论')

    def test_non_weighted_snapshot_cannot_replace_missing_support(self):
        for grade in ('D', '未核验', 'A | 核验 未核验'):
            with self.subTest(grade=grade):
                run = self.prepared('grade-' + str(len(grade)))
                path = os.path.join(run, 'ledger.md')
                self.write(path, common.read(path).replace('等级 A', '等级 ' + grade, 1))
                judge.cmd_judge_input(run, sources=['E1'])
                self.assertEqual(self.do_judge(run)[0], 0)
                verdict = judge.compute_verdict(run, self.run_json(run))
                self.assertEqual(verdict['claims'][0]['computed'], '未核验')
                self.assertEqual(verdict['status_max'], '无法形成可靠结论')
                row = verdict['material_coverage']['K1']
                self.assertNotIn('E1', row['valid_support'])
                self.assertFalse(row['support_covered'])
                self.assertFalse(row['complete'])

    def test_only_unweighted_material_is_not_complete(self):
        run = self.prepared()
        path = os.path.join(run, 'ledger.md')
        ledger = common.read(path)
        for grade in ('D', '未核验'):
            with self.subTest(grade=grade):
                self.write(path, ledger.replace('等级 A', '等级 ' + grade))
                _, report = judge.cmd_judge_input(run, sources=['E1'])
                row = self.run_json(run)['judge_input']['coverage']['K1']
                self.assertFalse(row['complete'])
                self.assertFalse(row['support_covered'])
                self.assertIn('WARN  K1 材料覆盖不足', report)

    def test_seat_ids_are_not_global_evidence(self):
        ledger = '## 证据台账\n- E3 | 支持 K1 | 等级 A\n## 主张台账\n- K1 | 事实 | 支持 A-E3 | 状态 稳固'
        self.assertTrue(judge.lint_ledger(ledger))
        self.assertEqual(judge._ids_after(['支持 A-E3, E4a'], '支持', 'E'), {'E4a'})

    def test_honest_insufficient_grade(self):
        run=self.prepared(); judge.cmd_judge_input(run)
        self.assertEqual(self.do_judge(run)[0],0)
        self.assertEqual(judge.compute_verdict(run,self.run_json(run))['status_max'],'无法形成可靠结论')

    def test_unknown_frozen_id_accept_verdict_check(self):
        run=self.prepared(); judge.cmd_judge_input(run,sources=['E1'])
        def inject(d):
            d['claims'][0]['id']='K999'
            for o in d['options']: o['necessary']=['K999']
        mapping=self.mapping(run)
        text=self.judge_text(os.path.basename(run),mapping['B'],list(mapping.values()),patch=inject)
        self.assertEqual(self.do_judge(run,text=text)[0],3)
        run2=self.prepared('second'); judge.cmd_judge_input(run2,sources=['E1']); self.do_judge(run2)
        mapping=self.mapping(run2)
        self.write(os.path.join(run2,'judge.md'),self.judge_text(os.path.basename(run2),mapping['B'],list(mapping.values()),patch=inject))
        with self.assertRaises(common.UsageError): judge.compute_verdict(run2,self.run_json(run2))
        self.assertIn('冻结台账',check.run_check(run2)[1])

    def test_local_scope_direct_verifier_no_degradation(self):
        run=self.new_run(); tasks.cmd_material_scope(run,'local-complete','Only frozen behavior')
        with self.assertRaises(common.UsageError): tasks.cmd_task(run,'HELPER-B',{})
        tasks.cmd_task(run,'VERIFY-1',{'QUESTION':'known defect','MATERIALS':self.src})
        a=self.attempt(run,'VERIFY-1'); prompt=common.read(os.path.join(run,a['task_file']))
        self.assertIn(self.src,prompt); self.assertIn('0（不做外部检索）',prompt)
        tasks.cmd_failed(run,'VERIFY-1','cancelled','test')
        for seat in 'ABC': self.do_seat(run,seat)
        self.assertNotIn('不能搜索，也没有检索员资料包',check.run_check(run)[1])
        self.assertIn('有依据的不需要外部检索',check.cmd_audit(run))

    def test_mixed_open_and_legacy_required_retrieval_disclosed(self):
        for scope in ('mixed-incomplete','open-current',None):
            run=self.new_run(name=scope or 'legacy')
            if scope: tasks.cmd_material_scope(run,scope,'current API needed','current API')
            self.do_seat(run,'B')
            self.assertIn('不能搜索，也没有检索员资料包',check.run_check(run)[1])
            with self.assertRaises(common.UsageError): tasks.cmd_material_scope(run,'local-complete','late')

    def test_skeleton_same_material_resume_new_material_generation(self):
        run=self.prepared(); judge.cmd_judge_input(run,sources=['E1']); tasks.cmd_task(run,'JUDGE',{})
        a=self.attempt(run,'JUDGE'); prompt=common.read(os.path.join(run,a['task_file']))
        self.assertIn(a['judge_fp'],prompt); self.assertIn('骨架',prompt)
        self.assertEqual(self.finish(run,'JUDGE',{'judge.md':'## 主张判定\npartial\n'})[0],3)
        tasks.cmd_task(run,'JUDGE',{},retry=True)
        self.assertIn('未完成稿',common.read(os.path.join(run,self.attempt(run,'JUDGE')['task_file'])))
        tasks.cmd_dispatched(run,'JUDGE','anthropic/claude-opus-5-5','retry'); tasks.cmd_failed(run,'JUDGE','interrupted','stopped')
        self.append(os.path.join(run,'ledger.md'),'\nnew material\n'); judge.cmd_judge_input(run,sources=['E1'])
        with self.assertRaises(common.UsageError): tasks.cmd_task(run,'JUDGE',{},retry=True,force=True)
        tasks.cmd_task(run,'JUDGE',{'NEW_MATERIALS':'1'})
        self.assertEqual(self.attempt(run,'JUDGE')['gen'],2)
        self.assertNotIn('未完成稿接着写',common.read(os.path.join(run,self.attempt(run,'JUDGE')['task_file'])))

    def test_new_input_invalidates_old_verdict(self):
        run=self.prepared(); self.judge_and_verdict(run)
        self.append(os.path.join(run,'ledger.md'),'\nnew fact\n'); judge.cmd_judge_input(run,sources=['E1'])
        with self.assertRaises(common.UsageError): judge.compute_verdict(run,self.run_json(run))

    def test_context_subject_names_vs_identity(self):
        run=self.new_run(); rid=os.path.basename(run)
        self.prep(run,mains={'A':self.seat_main(rid,'A',0,extra='比较 Claude 和 GPT；代码变量 A = 4；B 级来源。')})
        _,msg=judge.cmd_judge_input(run,sources=['E1'])
        self.assertFalse(any(x.startswith('WARN') and 'positions.md' in x for x in msg.splitlines()),msg)
        p=os.path.join(run,'r0/A.md'); self.write(p,common.read(p).replace('比较 Claude','我是 GPT。A = GPT；署名 Claude。比较 Claude'))
        _,msg=judge.cmd_judge_input(run,sources=['E1'])
        self.assertTrue(any(x.startswith('WARN') and '身份' in x for x in msg.splitlines()),msg)

    def test_release_integrity_and_recoverable_old_package(self):
        import json
        import shutil
        import zipfile
        from unittest import mock
        from mad import release
        ws=os.path.join(self.tmp,'package-workspace')
        for rel in release.collect():
            dst=os.path.join(ws,rel)
            os.makedirs(os.path.dirname(dst),exist_ok=True)
            shutil.copyfile(os.path.join(common.WORKSPACE,rel),dst)
        with mock.patch.object(common,'WORKSPACE',ws), mock.patch('mad.release.os.path.expanduser',return_value=self.tmp):
            out=os.path.join(ws,'exports'); os.makedirs(out)
            old=os.path.join(out,release.ZIP_PREFIX+'old.zip'); self.write(old,'old package retained')
            release.cmd_release(skip_tests=True)
            self.assertFalse(os.path.exists(old))
            trash=os.path.join(self.tmp,'.local/share/Trash/files')
            self.assertEqual(len(os.listdir(trash)),1)
            self.assertEqual(common.read(os.path.join(trash,os.listdir(trash)[0])),'old package retained')
            self.assertEqual(release.cmd_verify_release()[0],0)
            package=os.path.join(out,os.listdir(out)[0])
            with zipfile.ZipFile(package) as archive:
                self.assertIsNone(archive.testzip())
                manifest=json.loads(archive.read(release.ARC_ROOT+release.RELEASE_FILE))
                self.assertEqual(manifest['version'],release.package_version())
                self.assertTrue({'.gitignore','README.md'}.issubset(manifest['files']))
                self.assertFalse(any(rel.startswith('hosts/') for rel in manifest['files']))
                for rel,digest in manifest['files'].items():
                    self.assertEqual(common.sha256_bytes(archive.read(release.ARC_ROOT+rel)),digest)
            self.append(os.path.join(ws,'AGENTS.md'),'\ntampered\n')
            self.assertEqual(release.cmd_verify_release()[0],1)

    def test_reproduction_bundle_and_unknown_premise(self):
        run=self.prepared(); p=os.path.join(run,'ledger.md')
        bundle=os.path.join(self.src_dir,'reproduce.txt')
        self.write(bundle,'Frozen code: print(2+2)\nInput: 2,2\nCommand: python3 code.py\nOutput: 4\n')
        self.write(p,common.read(p).replace('等级 A','等级 A | 摘录 "Output: 4"'))
        judge.cmd_judge_input(run,sources=['E1='+bundle])
        self.assertTrue(self.run_json(run)['judge_input']['coverage']['K1']['complete'])
        mapping=self.mapping(run)
        def inject(d):
            d['claims'][0]['premises']=['K999']
            d['claims'].append({'id':'K999','support':'强','counter':'无','premises':[]})
        text=self.judge_text(os.path.basename(run),mapping['B'],list(mapping.values()),patch=inject)
        self.assertEqual(self.do_judge(run,text=text)[0],3)

    def test_valid_frozen_premise_and_unknown_evidence(self):
        run=self.prepared(); p=os.path.join(run,'ledger.md')
        self.write(p,common.read(p).replace('## 一致类型','- K2 (主持补充) | premise | 事实 | 关键度 中 | 支持 E1 | 状态 稳固\n\n## 一致类型'))
        judge.cmd_judge_input(run,sources=['E1']); mapping=self.mapping(run)
        def valid(d):
            d['claims'][0]['premises']=['K2']
            d['claims'].append({'id':'K2','support':'强','counter':'无','premises':[],'evidence':['E1']})
        text=self.judge_text(os.path.basename(run),mapping['B'],list(mapping.values()),patch=valid)
        self.assertEqual(self.do_judge(run,text=text)[0],0)
        self.assertEqual(judge.compute_verdict(run,self.run_json(run))['status_max'],'可推荐')
        data,errors=judge.parse_verdict_block(text.replace('"E1"','"E999"'),set(mapping.values()),common.read(os.path.join(run,'judge-input/ledger.md')))
        self.assertIsNone(data); self.assertTrue(any('E999' in e for e in errors))

    def test_accepted_judge_force_and_new_materials_never_resume(self):
        run=self.prepared(); self.judge_and_verdict(run)
        before=self.run_json(run)['tasks']['JUDGE']['attempts']
        for opts in ({},{'NEW_MATERIALS':'1'}):
            with self.assertRaises(common.UsageError): tasks.cmd_task(run,'JUDGE',opts,force=True)
        self.append(os.path.join(run,'ledger.md'),'\nchanged material\n')
        judge.cmd_judge_input(run,sources=['E1'])
        for opts in ({},{'NEW_MATERIALS':'1'}):
            with self.assertRaises(common.UsageError): tasks.cmd_task(run,'JUDGE',opts,force=True)
        self.assertEqual(self.run_json(run)['tasks']['JUDGE']['attempts'],before)
        tasks.cmd_task(run,'JUDGE',{},redo=True,reason='updated facts')
        a=self.attempt(run,'JUDGE'); self.assertEqual(a['gen'],2)
        self.assertNotIn('未完成稿接着写',common.read(os.path.join(run,a['task_file'])))
        tasks.cmd_dispatched(run,'JUDGE','anthropic/claude-opus-5-5','replacement')
        tasks.cmd_failed(run,'JUDGE','interrupted','partial')
        with self.assertRaises(common.UsageError): judge.compute_verdict(run,self.run_json(run))
        with self.assertRaises(common.UsageError): tasks.cmd_task(run,'JUDGE',{'NEW_MATERIALS':'1'},force=True)
        tasks.cmd_task(run,'JUDGE',{},retry=True)
        self.assertEqual(self.attempt(run,'JUDGE')['gen'],2)

    def test_objections_and_fixes_frozen_closure_all_gates(self):
        invalid=[
            {'objections':[{'target':'E1','issue':'x','affects':['K999']}]},
            {'objections':[{'target':'E999','issue':'x','affects':['K1']}]},
            {'objections':[{'target':'K999','issue':'x','affects':['K1']}]},
            {'objections':[{'target':['E1'],'issue':'x','affects':['K1']}]},
            {'objections':[{'target':'E1','issue':'x','affects':['E1']}]},
            {'must_fix':[{'kind':'事实','text':'fix','evidence':['E999']}]},
            {'must_fix':[{'kind':'事实','text':'fix','evidence':'E1'}]},
            {'must_fix':[{'kind':'事实','text':'fix','evidence':[1]}]},
            {'must_fix':[{'kind':'事实','text':'fix','evidence':['K1']}]},
        ]
        for i,patch in enumerate(invalid):
            with self.subTest(patch=patch):
                run=self.prepared('closure-'+str(i)); judge.cmd_judge_input(run,sources=['E1'])
                mapping=self.mapping(run)
                text=self.judge_text(os.path.basename(run),mapping['B'],list(mapping.values()),patch=lambda d:d.update(patch))
                self.assertEqual(self.do_judge(run,text=text)[0],3)
                self.assertEqual(self.do_judge(run,retry=True)[0],0)
                self.write(os.path.join(run,'judge.md'),text)
                with self.assertRaises(common.UsageError): judge.compute_verdict(run,self.run_json(run))
                self.assertNotEqual(check.run_check(run)[0],0)

    def test_descriptive_objection_target_and_valid_refs(self):
        run=self.prepared(); judge.cmd_judge_input(run,sources=['E1'])
        self.assertEqual(self.do_judge(run,objections=[{'target':'台账来源等级说明','issue':'format','affects':['K1'],'impact':'仅记录'}],must_fix=[{'kind':'事实','text':'fix','evidence':['E1']}])[0],0)
        self.assertEqual(judge.compute_verdict(run,self.run_json(run))['status_max'],'可推荐')

    def test_author_model_headers_and_signatures_warn_subjects_note(self):
        run=self.prepared(); judge.cmd_judge_input(run,sources=['E1'])
        p=os.path.join(run,'judge-input/positions.md')
        for sample in ('模型：GPT-6.1','Model: GPT-6.1','Author-model: GPT-6.1','作者模型：unknown/model','— GPT-6.1','署名：Claude'):
            self.write(p,sample)
            findings=judge.scan_judge_input(run,self.run_json(run),False)
            self.assertTrue(any(level=='WARN' and 'positions.md' in msg and '身份' in msg for level,msg in findings),sample)
        for sample in ('比较 GPT-6.1 与 Claude 的能力','变量 A = 4；B 级证据','文章研究 Model: GPT-6.1 的性能'):
            self.write(p,sample)
            findings=judge.scan_judge_input(run,self.run_json(run),False)
            self.assertFalse(any(level in ('WARN','FAIL') and 'positions.md' in msg for level,msg in findings),sample)
