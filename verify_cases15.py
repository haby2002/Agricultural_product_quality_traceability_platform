"""Offline checks use original SQL/corpus fixtures and simulated model responses.

--live additionally checks the actual MySQL / BGE-M3 / pgvector evidence path.
Neither mode claims to test OpenRouter connectivity.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import re
import sqlite3
import sys
import unittest
from unittest.mock import Mock, patch

from app import app
import extraction
from glm import ModelError
import qa
import retrieval

ROOT = Path(__file__).resolve().parent
CORPUS = [json.loads(line) for line in (ROOT / "data/case4-corpus.jsonl").read_text(encoding="utf-8").splitlines()]
PARAGRAPHS = {p["paragraph_id"]: p for p in CORPUS}


def original_inserts(sql, table):
    return re.search(r"INSERT INTO " + table + r" VALUES\s*([\s\S]*?);", sql)[0]


class Cursor:
    def __init__(self, connection):
        self.cursor = connection.cursor()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.cursor.close()
    def execute(self, sql, parameters=()):
        self.cursor.execute(sql.replace("%s", "?"), parameters)
    def fetchone(self):
        row = self.cursor.fetchone()
        return dict(row) if row is not None else None
    def fetchall(self):
        return [dict(row) for row in self.cursor.fetchall()]


class Connection:
    def __init__(self, database):
        self.db = database
    def __enter__(self):
        return self
    def __exit__(self, *args):
        if args[0]: self.db.rollback()
    def cursor(self, *args):
        return Cursor(self.db)
    def commit(self):
        self.db.commit()


def fixture_database():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""CREATE TABLE suppliers(supplier_id TEXT, name TEXT);
        CREATE TABLE batches(batch_id TEXT, supplier_id TEXT, external_code TEXT, category TEXT);
        CREATE TABLE all_inspections(record_id TEXT, report_id TEXT, batch_id TEXT, inspection_date TEXT,
        stage TEXT, confirmation_status TEXT, item TEXT, value_mg_kg NUMERIC, result_state TEXT, decision TEXT);""")
    sql = (ROOT / "data/01-snapshot.sql").read_text(encoding="utf-8")
    for table in ("suppliers", "batches", "inspections"):
        insert = original_inserts(sql, table)
        db.executescript(insert.replace("INSERT INTO inspections", "INSERT INTO all_inspections"))
    return db


class Cases15(unittest.TestCase):
    def setUp(self):
        self.db = fixture_database()
        self.client = app.test_client()
        self.fake = Mock(MODEL_ID="openrouter/free")
        self.fake.complete.return_value = {"content": json.dumps({"statement_ids": ["measurement", "limit", "comparison", "decision"]}),
                                           "model": "test/simulated", "request_id": "offline-fixture"}

    def tearDown(self):
        self.db.close()

    def database(self, role):
        scope = {"s01": "supplier_id='S01'", "course": "supplier_id IN ('S01','S02')",
                 "extended": "supplier_id BETWEEN 'S03' AND 'S20'"}[role]
        self.db.execute("DROP VIEW IF EXISTS inspections")
        self.db.execute("CREATE VIEW inspections AS SELECT * FROM all_inspections WHERE confirmation_status='已确认' "
                        "AND batch_id IN (SELECT batch_id FROM batches WHERE " + scope + ")")
        return Connection(self.db)

    def evidence(self, role, record, question):
        return deepcopy([p for p in CORPUS if p["record_id"] == record["record_id"]])

    def candidate(self, identity, value, units, state="数值", limit=None, limit_unit=None):
        p = PARAGRAPHS[identity]
        return dict(kind="detection", report_id=p["report_id"], paragraph_id=identity, item="X-01",
                    original_value=value, original_unit=units, result_state=state,
                    limit_value=limit, limit_unit=limit_unit, evidence=p["content"])

    def test_extraction_public_cases_and_errors(self):
        for identity, value, units, state, limit, lu, expected in (
            ("P03-01", 630, "μg/kg", "数值", 500, "μg/kg", "0.630"),
            ("P10-01", None, None, "未检出", None, None, None),
            ("P08-01", 0.61, "mg/kg", "数值", None, None, "0.61"),
            ("P03-05-2-01", 570, "μg/kg", "数值", 500, "μg/kg", "0.570"),
            ("P03-07-3-01", None, None, "未检出", 0.5, "mg/kg", None),
        ):
            with self.subTest(paragraph=identity):
                c = self.candidate(identity, value, units, state, limit, lu)
                result = extraction.validate(c, PARAGRAPHS[identity])
                self.assertTrue(result["valid"], result)
                self.assertEqual(result["normalized"]["value_mg_kg"], expected)
        wrong = self.candidate("P10-01", 0, "mg/kg", "未检出")
        self.assertFalse(extraction.validate(wrong, PARAGRAPHS["P10-01"])["valid"])
        for key, value in (("original_value", True), ("original_value", "NaN"), ("original_value", -1),
                           ("original_value", 0.63), ("original_unit", "g/kg"), ("original_unit", {}),
                           ("report_id", "P04"), ("evidence", "伪造摘录")):
            c = self.candidate("P03-01", 630, "μg/kg", limit=500, limit_unit="μg/kg")
            c[key] = value
            self.assertFalse(extraction.validate(c, PARAGRAPHS["P03-01"])["valid"], key)
        c = self.candidate("P08-01", .61, "mg/kg", limit=.5, limit_unit="mg/kg")
        self.assertFalse(extraction.validate(c, PARAGRAPHS["P08-01"])["valid"])
        c = dict(kind="archive", report_id="P03", paragraph_id="P03-02", item=None, original_value=None,
                 original_unit=None, result_state=None, limit_value=None, limit_unit=None, evidence=PARAGRAPHS["P03-02"]["content"])
        self.assertTrue(extraction.validate(c, PARAGRAPHS["P03-02"])["valid"])

    def test_qa_public_cases_and_no_model_on_missing_conflict_denied(self):
        with patch("qa.database", self.database), patch("qa.retrieval.evidence_for_record", self.evidence):
            for batch, role, expected, record in (("B01", "s01", "证据齐全", "D03"), ("B05", "s01", "证据缺失", "D08"),
                                                 ("B06", "s01", "证据冲突", "D09"), ("B03-05", "extended", "证据齐全", "D03-05-2")):
                self.fake.complete.reset_mock()
                answer = qa.answer(role, batch, "2026-11-01", "2026-12-01", "解释当前复检", self.fake, "test-key")
                self.assertEqual(answer["status"], expected)
                self.assertEqual(answer["record"]["record_id"], record)
                self.assertEqual(answer["model_called"], expected == "证据齐全")
                if expected == "证据齐全":
                    self.assertTrue(all(e["record_id"] == record and "归档" not in e["content"] for e in answer["evidence"]))
                else: self.fake.complete.assert_not_called()
            with patch("qa.retrieval.evidence_for_record") as retrieve:
                denied = [qa.answer("s01", b, "2026-11-01", "2026-12-01", "问题", self.fake, "test-key")
                          for b in ("B02", "B03-05", "B-NOT-FOUND")]
                self.assertTrue(all(a == qa.unavailable() for a in denied))
                retrieve.assert_not_called()

    def test_latest_boundaries_pending_nondetected_and_same_day_tie(self):
        with patch("qa.database", self.database):
            self.assertEqual(qa.latest_record("extended", "B03-05", "2026-11-01", "2026-12-01")["record_id"], "D03-05-2")
            self.assertEqual(qa.latest_record("extended", "B03-14", "2026-11-01", "2026-12-01")["result_state"], "未检出")
            self.assertIsNone(qa.latest_record("s01", "B04", "2026-11-01", "2026-12-01"))
            self.assertEqual(qa.latest_record("s01", "B03", "2026-11-01", "2026-12-01")["record_id"], "D06")
            self.db.execute("INSERT INTO all_inspections VALUES ('ZZ','PZZ','B01','2026-11-20','复检','已确认','X-01',.5,'数值','合格')")
            self.assertEqual(qa.latest_record("s01", "B01", "2026-11-01", "2026-12-01")["record_id"], "ZZ")

    def test_model_failure_or_unverified_text_uses_verified_facts(self):
        with patch("qa.database", self.database), patch("qa.retrieval.evidence_for_record", self.evidence):
            for response in ({"answer": "伪造：B02有毒"}, {"statement_ids": ["decision"]}, {"statement_ids": [{}, 1, 2, 3]}):
                self.fake.complete.return_value["content"] = json.dumps(response)
                result = qa.answer("s01", "B01", "2026-11-01", "2026-12-01", "问题", self.fake, "test-key")
                self.assertIn("未通过核验", result["generation"])
                self.assertNotIn("有毒", result["answer"])
            self.fake.complete.side_effect = ModelError("test unavailable")
            result = qa.answer("s01", "B01", "2026-11-01", "2026-12-01", "问题", self.fake, "test-key")
            self.assertIn("调用失败", result["generation"])

    def test_mismatched_report_and_archive_never_support_answer(self):
        with patch("qa.database", self.database):
            record = qa.latest_record("s01", "B01", "2026-11-01", "2026-12-01")
        for paragraphs in ([PARAGRAPHS["P02-01"]], [PARAGRAPHS["P03-02"]], [PARAGRAPHS["P04-01"]]):
            state, _, evidence, _ = qa.prepare(record, paragraphs)
            self.assertEqual(state, "证据缺失")
            self.assertEqual(evidence, [])

    def test_extraction_persistence_review_export_and_api_scope(self):
        self.db.executescript("CREATE TABLE sources(source_id TEXT PRIMARY KEY); CREATE TABLE paragraphs(paragraph_id TEXT PRIMARY KEY);")
        schema = re.search(r"CREATE TABLE IF NOT EXISTS extractions [\s\S]*?;", (ROOT / "data/03-case2.sql").read_text(encoding="utf-8"))[0]
        self.db.executescript(schema.replace("CURRENT_TIMESTAMP(6)", "CURRENT_TIMESTAMP"))
        self.db.execute("INSERT INTO sources VALUES ('D03')"); self.db.execute("INSERT INTO paragraphs VALUES ('P03-01')")
        def detail(role, identity):
            return {"source_id": "D03", "report_id": "P03", "paragraphs": [PARAGRAPHS["P03-01"]]} if role == "s01" and identity == "D03" else None
        c = self.candidate("P03-01", 630, "μg/kg", limit=500, limit_unit="μg/kg")
        model = Mock(MODEL_ID="openrouter/free")
        model.complete.return_value = {"content": json.dumps(c), "model": "test/simulated", "request_id": "offline"}
        with patch("association.source_detail", detail), patch("association.case2_connection", lambda: Connection(self.db)), \
             patch("association.visible_sources", return_value=[{"source_id": "D03"}]), patch("app.model_key", return_value="fixture"), \
             patch("app.openrouter_client", model):
            answer = self.client.post("/api/extraction/generate", json={"role": "s01", "source_id": "D03", "paragraph_id": "P03-01"})
            self.assertEqual(answer.status_code, 200, answer.json)
            identity = answer.json["extraction_id"]
            original = self.db.execute("SELECT raw_output FROM extractions").fetchone()[0]
            wrong = dict(c, original_value=0.63)
            response = self.client.post(f"/api/extraction/{identity}/review", json={"role":"s01", "candidate":wrong,"note":"测试错误换算","confirm":True})
            self.assertFalse(response.json["saved"])
            response = self.client.post(f"/api/extraction/{identity}/review", json={"role":"s01", "candidate":c,"note":"已逐项核对原文","confirm":True})
            self.assertTrue(response.json["saved"])
            exported = self.client.get("/api/extraction/export?role=s01").json
            self.assertEqual(exported["rows"][0]["reviewed_candidate"], c)
            self.assertEqual(self.db.execute("SELECT raw_output FROM extractions").fetchone()[0], original)
            self.assertEqual(self.client.get("/api/extraction/sources/D03?role=extended").status_code, 400)
            self.assertEqual(self.client.post(f"/api/extraction/{identity}/review", json={"role":"extended", "candidate":c,"note":"测试","confirm":True}).status_code,400)

    def test_api_validation_guests_and_template(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        response = self.client.post("/api/qa/answer", json={"role": "guest"})
        self.assertEqual(response.json, qa.unavailable())
        for changes in ({"from_date":""}, {"from_date":"2026-12-01"}, {"batch_id":12}, {"role":"unknown"}):
            payload = dict(role="s01", batch_id="B01", from_date="2026-11-01", to_date="2026-12-01", question="问题")
            payload.update(changes)
            self.assertEqual(self.client.post("/api/qa/answer", json=payload).status_code, 400)
        with patch("qa.database", self.database), patch("qa.retrieval.evidence_for_record", self.evidence), patch("app.model_key", return_value=None):
            answer = self.client.post("/api/qa/answer", json=dict(role="s01", batch_id="B01", from_date="2026-11-01", to_date="2026-12-01", question="问题"))
            self.assertEqual(answer.status_code, 200)
            self.assertFalse(answer.json["model_called"])

    def test_semantic_evidence_is_scoped_before_embedding(self):
        connection, cursor = Mock(), Mock()
        connection.cursor.return_value = cursor
        record = dict(record_id="D03", batch_id="B01", inspection_date="2026-11-20", stage="复检", confirmation_status="已确认")
        with patch("retrieval.batches_for", return_value=["B01"]), patch("retrieval.vector_db", return_value=connection), \
             patch("retrieval.version_info", return_value=dict(index_id="fixture", indexed_at="now", model_digest="digest")), \
             patch("retrieval.count", return_value=1), patch("retrieval.model_digest", return_value="digest"), \
             patch("retrieval.embed", return_value=["[0.1]"]) as embed, patch("retrieval.ranked", return_value=[]) as rank:
            retrieval.evidence_for_record("s01", record, "问题")
            where, values = rank.call_args.args[1:3]
            self.assertIn("record_id = %s", where)
            self.assertIn("report_date = %s", where)
            self.assertIn("batch_id = ANY", where)
            self.assertIn("D03", values)
            self.assertIn("2026-11-20", values)
            with patch("retrieval.count", return_value=0):
                embed.reset_mock()
                self.assertEqual(retrieval.evidence_for_record("s01", record, "问题"), [])
                embed.assert_not_called()
        with patch("retrieval.batches_for", return_value=[]), patch("retrieval.vector_db") as db:
            self.assertEqual(retrieval.evidence_for_record("s01", record, "问题"), [])
            db.assert_not_called()


def live():
    results = []
    for role, batch, expected in (("s01", "B01", "证据齐全"), ("s01", "B05", "证据缺失"),
                                  ("s01", "B06", "证据冲突"), ("s01", "B02", "不可查询"),
                                  ("extended", "B03-05", "证据齐全"), ("s01", "B03-05", "不可查询")):
        answer = qa.answer(role, batch, "2026-11-01", "2026-12-01", "解释当前复检判定及依据", None, None)
        assert answer["status"] == expected, answer
        results.append({"role": role, "batch": batch, "result": answer})
    print(json.dumps({"mode": "live databases and embeddings, no cloud model", "cases": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if "--live" in sys.argv:
        live()
    else:
        unittest.main(verbosity=2)
