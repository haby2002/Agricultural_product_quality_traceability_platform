"""Regression across supplied data and constructed counterexamples, without cloud calls."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from app import app
import extraction
from lab import LabError, verify_sql
import qa
import query_support as qs
from verify_cases15 import CORPUS, fixture_database, original_inserts

ROOT = Path(__file__).resolve().parent


class Workflow(unittest.TestCase):
    def test_outside_role_is_not_reported_as_matching_empty_results(self):
        suppliers=['S03','S04'];batches=['B03-01','B04-01']
        for question in ('S01在2026年11月哪些批次复检没过？','查看B01历史','查看B99-99历史'):
            self.assertIsNotNone(qs.access_hint(question,suppliers,batches,'S03–S20'))
        self.assertEqual(qs.access_hint('查看B01历史',suppliers,batches,'S03–S20'),qs.access_hint('查看B99-99历史',suppliers,batches,'S03–S20'))
        self.assertIsNone(qs.access_hint('S03在2026年11月哪些批次复检没过？',suppliers,batches,'S03–S20'))
        from app import RoleDenied
        with app.test_client() as client, patch('app.check_query_access',side_effect=RoleDenied('范围不符')), \
             patch('app.openrouter_client.complete') as model,patch('app.execute') as execute:
            q='S01在2026年11月哪些批次最新复检没过？'
            self.assertEqual(client.post('/api/generate',json=dict(role='extended',question=q)).status_code,403)
            self.assertEqual(client.post('/api/run',json=dict(role='extended',question=q,sql='SELECT batch_id FROM batches',reviewed=True)).status_code,403)
            model.assert_not_called();execute.assert_not_called()

    def test_clarify_without_calling_model_or_needing_key(self):
        client = app.test_client()
        for text in ("S01供应商11月有哪些批次复检没过？", "十一月复检没过的有哪些", "这批为什么没过？"):
            with self.subTest(text=text), patch("app.openrouter_client.complete") as model:
                r = client.post("/api/generate", json={"role":"s01", "question":text})
                self.assertEqual(r.status_code, 200)
                self.assertIn("clarification", r.json)
                self.assertFalse(r.json["model_called"])
                model.assert_not_called()
        for text in ("S01在2026年11月哪些批次最新复检没过？", "帮我看看s01在2026年十一月哪些批次复检不合格", "S01在2026-11最后一次复检没过的批次"):
            scope=qs.latest_scope(text)
            self.assertEqual(scope["suppliers"], ["S01"])
            self.assertEqual((scope["from_date"],scope["to_date"]), ("2026-11-01","2026-12-01"))
        self.assertIsNone(qs.latest_scope('教学供应商甲在2026年11月哪些批次复检不合格'))
        self.assertIsNone(qs.latest_scope('S01上个月哪些批次最新复检没过'))
        self.assertIsNone(qs.clarify('S01今年11月哪些批次复检没过'))

    def test_date_function_compatibility_does_not_relax_readonly(self):
        sql="SELECT DATE_FORMAT(inspection_date,'%Y-%m') AS month FROM inspections"
        self.assertIn("DATE_FORMAT", verify_sql(sql))
        self.assertIn("CURRENT_DATE", verify_sql('SELECT CURRENT_DATE FROM inspections'))
        self.assertIn("EXISTS", verify_sql('SELECT batch_id FROM batches b WHERE EXISTS (SELECT 1 FROM inspections i WHERE i.batch_id=b.batch_id)'))
        for sql in ("DELETE FROM inspections", "SELECT SLEEP(3) FROM inspections", "SELECT LOAD_FILE('/etc/passwd') FROM inspections", "SELECT * FROM lab_snapshot.inspections", "SELECT * FROM inspections; DROP TABLE batches"):
            with self.subTest(sql=sql), self.assertRaises(LabError): verify_sql(sql)

    def test_model_column_hallucination_is_rejected_before_database(self):
        for sql in ("SELECT batch_id FROM inspections WHERE supplier_id='S01'",
                    "SELECT i.nonexistent FROM inspections i",
                    "SELECT b.record_id FROM batches b"):
            with self.subTest(sql=sql), self.assertRaises(LabError): verify_sql(sql)
        sql="SELECT i.record_id FROM inspections i JOIN batches b ON i.batch_id=b.batch_id WHERE b.supplier_id='S01'"
        self.assertIn('record_id',verify_sql(sql))

    def test_all_original_paragraphs_and_illegal_candidates(self):
        db=sqlite3.connect(":memory:"); db.row_factory=sqlite3.Row
        db.execute("CREATE TABLE paragraphs(report_id TEXT,paragraph_id TEXT,content TEXT)")
        db.executescript(original_inserts((ROOT/'data/03-case2.sql').read_text(encoding='utf-8'), 'paragraphs').split('ON DUPLICATE KEY')[0].rstrip().rstrip(';')+';')
        paragraphs=[dict(row) for row in db.execute('SELECT * FROM paragraphs')]
        self.assertEqual(len(paragraphs),2191)
        kinds={"detection":0,"archive":0}
        for p in paragraphs:
            facts=extraction.report_facts(p['content']); kinds[facts['kind']]+=1
            c={**facts,'report_id':p['report_id'],'paragraph_id':p['paragraph_id'],'evidence':p['content']}
            self.assertTrue(extraction.validate(c,p)['valid'],p['paragraph_id'])
            self.assertFalse(extraction.validate({**c,'report_id':'WRONG'},p)['valid'])
            self.assertFalse(extraction.validate({**c,'evidence':'不存在的摘录'},p)['valid'])
        self.assertEqual(kinds,{'detection':1110,'archive':1081})
        self.assertEqual(sum(p['paragraph_id'].startswith('PU') and '检测值为' in p['content'] for p in paragraphs),18)
        db.close()

    def test_all_suppliers_and_three_months_against_independent_python_selection(self):
        db=fixture_database()
        db.execute('CREATE VIEW inspections AS SELECT * FROM all_inspections WHERE confirmation_status="已确认"')
        all_rows=[dict(r) for r in db.execute('SELECT * FROM all_inspections')]
        batch_supplier={r['batch_id']:r['supplier_id'] for r in db.execute('SELECT * FROM batches')}
        checked=0
        for supplier in sorted(set(batch_supplier.values())):
            for month in (10,11,12):
                scope=qs.latest_scope(f'{supplier}在2026年{month}月哪些批次最新复检没过？')
                latest={}
                for r in all_rows:
                    if batch_supplier.get(r['batch_id'])!=supplier or r['stage']!='复检' or r['confirmation_status']!='已确认': continue
                    if not scope['from_date']<=r['inspection_date']<scope['to_date']: continue
                    prev=latest.get(r['batch_id'])
                    if not prev or (r['inspection_date'],r['record_id'])>(prev['inspection_date'],prev['record_id']): latest[r['batch_id']]=r
                expected=sorted((r['batch_id'],r['record_id']) for r in latest.values() if r['decision']=='不合格')
                actual=sorted((r['batch_id'],r['record_id']) for r in db.execute(qs.baseline(scope)))
                self.assertEqual(actual,expected,(supplier,month));checked+=1
        self.assertEqual(checked,60)
        db.close()

    def test_current_month_and_global_latest_mistakes_are_detected(self):
        db=fixture_database();db.execute('CREATE VIEW inspections AS SELECT * FROM all_inspections WHERE confirmation_status="已确认"')
        scope=qs.latest_scope('S01在2026年11月哪些批次最新复检没过？')
        ref=db.execute(qs.baseline(scope));columns=[c[0] for c in ref.description];rows=[list(r) for r in ref.fetchall()]
        reference={'columns':columns,'rows':rows,'count':len(rows)}
        wrong={'columns':['batch_id'],'rows':[['B01'],['B03'],['B05'],['B06']],'count':4}
        self.assertFalse(qs.compare(wrong,reference)['matches'])
        # A December inspection must not change the latest inspection *within November*.
        db.execute("INSERT INTO all_inspections VALUES ('ZZ-DEC','PZZ','B01','2026-12-10','复检','已确认','X-01',.1,'数值','合格')")
        ref2=list(db.execute(qs.baseline(scope)))
        self.assertIn(('B01','D03'),[(r['batch_id'],r['record_id']) for r in ref2])
        db.close()

    def test_report_and_item_mismatch_never_support_answer(self):
        p=deepcopy(next(r for r in CORPUS if r['paragraph_id']=='P03-01'))
        record=dict(record_id='D03',report_id='P03',item='X-01',batch_id='B01',inspection_date='2026-11-20',stage='复检',confirmation_status='已确认',value_mg_kg='.63',result_state='数值',decision='不合格')
        self.assertEqual(qa.prepare(record,[p])[0],'证据齐全')
        for key,value in (('report_id','WRONG'),('batch_id','B02'),('record_id','D02'),('report_date','2026-11-08')):
            wrong={**p,key:value}
            self.assertEqual(qa.prepare(record,[wrong])[0],'证据缺失',key)
        self.assertEqual(qa.prepare({**record,'item':'X-02'},[p])[0],'证据缺失')

    def test_transferred_source_requires_confirmed_detection(self):
        with app.test_client() as client, patch('extraction.history',return_value=[]), patch('association.confirm_sources') as confirm:
            response=client.post('/api/associations/confirm',json=dict(role='s01',source_ids=['D03'],batch_id='B01',evidence='构造测试',require_extraction=True))
            self.assertEqual(response.status_code,400); confirm.assert_not_called()

    def test_csv_empty_is_valid_and_guest_denied(self):
        with app.test_client() as client, patch('extraction.tabular',return_value=[]):
            response=client.get('/api/extraction/export?role=s01&format=csv')
            self.assertEqual(response.status_code,200);self.assertIn('source_id',response.get_data(as_text=True))
            self.assertEqual(client.get('/api/extraction/export?role=guest&format=csv').status_code,403)

    def test_manual_annotation_requires_no_model_and_keeps_label(self):
        from verify_cases15 import Cases15, Connection
        fixture=Cases15();fixture.setUp()
        try:
            schema=(ROOT/'data/03-case2.sql').read_text(encoding='utf-8')
            import re
            fixture.db.executescript('CREATE TABLE sources(source_id TEXT PRIMARY KEY);CREATE TABLE paragraphs(paragraph_id TEXT PRIMARY KEY);')
            table=re.search(r'CREATE TABLE IF NOT EXISTS extractions [\s\S]*?;',schema)[0]
            fixture.db.executescript(table.replace('CURRENT_TIMESTAMP(6)','CURRENT_TIMESTAMP'))
            fixture.db.execute("INSERT INTO sources VALUES ('D03')");fixture.db.execute("INSERT INTO paragraphs VALUES ('P03-01')")
            p=next(r for r in CORPUS if r['paragraph_id']=='P03-01')
            with patch('association.source_detail',return_value={'source_id':'D03','report_id':'P03','paragraphs':[p]}), patch('association.case2_connection',lambda:Connection(fixture.db)), patch('app.openrouter_client.complete') as model:
                response=fixture.client.post('/api/extraction/manual',json={'role':'s01','source_id':'D03','paragraph_id':'P03-01'})
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json['model_info']['model'],'manual/annotation')
                self.assertFalse(response.json['validation']['valid'])
                self.assertEqual(response.json['state'],'pending')
                model.assert_not_called()
        finally:fixture.tearDown()

    def test_key_storage_requires_explicit_opt_in(self):
        with app.test_client() as client, patch.dict(app.config, {"SESSION_MODEL_KEYS":{},"VERIFIED_MODELS":{}}), \
             patch('app.openrouter_client.complete'), patch('app.set_key') as save:
            key='fixture-local-key-not-real'
            response=client.post('/api/model/connection',json={'provider':'openrouter','key':key})
            self.assertEqual(response.status_code,200);save.assert_not_called()
            response=client.post('/api/model/connection',json={'provider':'openrouter','key':key,'remember':True})
            self.assertTrue(response.json['remembered']);save.assert_called_once()
            self.assertNotIn(key,response.get_data(as_text=True))


if __name__=='__main__': unittest.main(verbosity=2)
