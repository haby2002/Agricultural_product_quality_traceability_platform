"""Run the publicly specified checks against the running teaching database."""
from importlib.metadata import version
import io
import json
import os
from unittest.mock import patch
from urllib.error import HTTPError

import pymysql

from app import app
from association import analyze, batch_index, case2_connection, normalize, source_rows
from glm import API_URL, MODEL_ID
from openrouter_client import API_URL as OPENROUTER_API_URL, MODEL_ID as OPENROUTER_MODEL_ID
from spark import API_URL as SPARK_API_URL, MODEL_ID as SPARK_MODEL_ID
from lab import DATA_VERSION, database, execute


CASES = {
    "T04": ("s01", "查询 S01 在 2026 年 11 月当前复检不合格的批次"),
    "T12": ("extended", "查询授权范围内 2026 年 11 月当前复检不合格的批次"),
    "T13": ("extended", "复核 B03-08、B03-14 在 2026 年 11 月的当前复检是否不合格，并返回选中的两条记录"),
}


def replay_sql(case, faulty=False):
    scope = {
        "T04": "AND b.supplier_id = 'S01'",
        "T12": "",
        "T13": "AND b.batch_id IN ('B03-08', 'B03-14')",
    }[case]
    early = "AND i.decision = '不合格'" if faulty else ""
    late = "AND decision = '不合格'" if case != "T13" else ""
    return f"""WITH ranked AS (
    SELECT b.batch_id, i.record_id, i.inspection_date, i.result_state, i.decision,
           ROW_NUMBER() OVER (
               PARTITION BY b.batch_id
               ORDER BY i.inspection_date DESC, i.record_id DESC
           ) AS position_no
    FROM batches AS b
    JOIN suppliers AS s ON s.supplier_id = b.supplier_id
    JOIN inspections AS i ON i.batch_id = b.batch_id
    WHERE i.inspection_date >= '2026-11-01' AND i.inspection_date < '2026-12-01'
      AND i.stage = '复检' AND i.confirmation_status = '已确认'
      {scope}
      {early}
)
SELECT batch_id, record_id, inspection_date, decision, result_state
FROM ranked
WHERE position_no = 1 {late}
ORDER BY batch_id;"""


def verify_public_cases():
    expected = {
        "T04": {"B01": "D03", "B05": "D08", "B06": "D09"},
        "T12": {
            f"B{supplier:02d}-{batch}": f"D{supplier:02d}-{batch}-{record}"
            for supplier in range(3, 21)
            for batch, record in (("05", 2), ("11", 3), ("17", 3), ("20", 2))
        },
        "T13": {"B03-08": "D03-08-3", "B03-14": "D03-14-3"},
    }
    cases = {}
    for code, (role, question) in CASES.items():
        actual = execute(role, replay_sql(code))
        pairs = {row[0]: row[1] for row in actual["rows"]}
        assert pairs == expected[code]
        assert len(pairs) == actual["count"]
        cases[code] = {
            "role": role, "question": question, "count": actual["count"],
            "columns": actual["columns"], "rows": actual["rows"],
        }
        if code != "T13":
            assert {row[3] for row in actual["rows"]} == {"不合格"}
        else:
            assert [row[3:] for row in actual["rows"]] == [["合格", "数值"], [None, "未检出"]]
    faulty_t04 = execute("s01", replay_sql("T04", faulty=True))["rows"]
    faulty_t13 = execute("extended", replay_sql("T13", faulty=True))["rows"]
    assert ["B03", "D05"] in [row[:2] for row in faulty_t04]
    assert [row[3] for row in faulty_t13] == ["不合格", "不合格"]
    return cases, {"T04": faulty_t04, "T13": faulty_t13}


def verify_permissions():
    with database("s01") as connection, connection.cursor() as cursor:
        cursor.execute("SELECT VERSION()")
        mysql_version = cursor.fetchone()[0]
        cursor.execute("SELECT supplier_id FROM suppliers")
        assert cursor.fetchall() == (("S01",),)
        for query in (
            "SELECT batch_id FROM lab_extended.batches LIMIT 1",
            "SELECT batch_id FROM lab_snapshot.batches LIMIT 1",
            "UPDATE batches SET category = category WHERE 1 = 0",
        ):
            try:
                cursor.execute(query)
            except pymysql.MySQLError as error:
                assert error.args[0] in {1044, 1142, 1143}
            else:
                raise AssertionError("Database permitted an unauthorized operation")
    with database("course") as connection, connection.cursor() as cursor:
        cursor.execute("SELECT supplier_id FROM suppliers ORDER BY supplier_id")
        assert cursor.fetchall() == (("S01",), ("S02",))
    with database("extended") as connection, connection.cursor() as cursor:
        cursor.execute("SELECT supplier_id FROM suppliers ORDER BY supplier_id")
        assert cursor.fetchall() == tuple((f"S{i:02d}",) for i in range(3, 21))
    with app.test_client() as client:
        def run(role, sql, reviewed=True):
            return client.post("/api/run", json={
                "role": role, "sql": sql, "reviewed": reviewed,
            })

        assert run("guest", replay_sql("T04")).status_code == 403
        assert run("s01", replay_sql("T04"), reviewed=False).status_code == 400
        assert run("s01", "UPDATE batches SET category = category WHERE 1 = 0").status_code == 400
        assert run("s01", "SELECT batch_id FROM lab_extended.batches").status_code == 400
        good = run("s01", replay_sql("T04"))
        assert good.status_code == 200 and good.json["count"] == 3
    return mysql_version


def verify_product_views():
    with app.test_client() as client:
        home = client.get("/")
        assert home.status_code == 200
        assert all(code.encode() not in home.data for code in CASES)
        workspace = client.get("/api/workspace?role=extended")
        assert workspace.status_code == 200
        assert len(workspace.json["suppliers"]) == 18
        assert workspace.json["counts"]["batches"] == 360
        ledger = client.get("/api/batches?role=extended&supplier=S03&page=2")
        assert ledger.status_code == 200 and ledger.json["total"] == 20
        assert len(ledger.json["rows"]) == 5
        located = client.get("/api/batches?role=extended&q=B03-14")
        assert [b["batch_id"] for b in located.json["rows"]] == ["B03-14"]
        detail = client.get("/api/batches/B03-14?role=extended")
        assert detail.status_code == 200
        current = detail.json["records"][0]
        assert (current["record_id"], current["result_state"], current["decision"]) == ("D03-14-3", "未检出", None)
        assert client.get("/api/batches/B03-14?role=s01").status_code == 404


def verify_model_integration():
    generated = replay_sql("T04")
    seen = []

    def fake_api(request, timeout):
        assert timeout == 45 and request.full_url == API_URL
        assert request.get_header("Authorization") == "Bearer local-verification-key"
        body = json.loads(request.data)
        assert body["model"] == MODEL_ID
        assert body["thinking"] == {"type": "disabled"}
        seen.append(body)
        text = "OK" if len(body["messages"]) == 1 else generated
        data = {"model": MODEL_ID, "id": "verify-request", "choices": [{"message": {"content": text}}]}
        return io.BytesIO(json.dumps(data).encode())

    with app.test_client() as client, patch.dict(app.config), patch.dict(os.environ, {"ZHIPU_API_KEY": ""}):
        with patch("glm.urlopen", fake_api), patch("app.execute") as execute_mock:
            connection = client.post("/api/model/connection", json={"provider": "glm", "key": "local-verification-key"})
            result = client.post("/api/generate", json={"role": "s01", "provider": "glm", "question": CASES["T04"][1]})
            assert connection.status_code == 200 and connection.json["verified"]
            assert result.status_code == 200 and result.json["model"] == MODEL_ID
            assert result.json["raw"] == generated == result.json["sql"]
            assert result.json["validation_error"] is None
            assert seen[1]["messages"][1]["content"] == [{"type": "text", "text": CASES["T04"][1]}]
            assert "选完最新记录" in seen[1]["messages"][0]["content"]
            assert b"local-verification-key" not in connection.data + result.data
            execute_mock.assert_not_called()


def verify_spark_integration():
    generated = replay_sql("T04")
    fixture_password = "spark-local-verification"

    def fake_api(request, timeout):
        assert timeout == 45 and request.full_url == SPARK_API_URL
        assert request.get_header("Authorization") == f"Bearer {fixture_password}"
        body = json.loads(request.data)
        assert body["model"] == SPARK_MODEL_ID
        assert len(body["messages"]) == 1 and body["messages"][0]["role"] == "user"
        prompt = body["messages"][0]["content"]
        if "这是连通性测试" in prompt:
            content = "OK"
        else:
            assert "选完最新记录" in prompt and CASES["T04"][1] in prompt
            content = generated
        data = {"model": SPARK_MODEL_ID, "id": "spark-verification", "choices": [{"message": {"content": content}}]}
        return io.BytesIO(json.dumps(data).encode())

    with app.test_client() as client, patch.dict(app.config, {"SESSION_MODEL_KEYS": {}, "VERIFIED_MODELS": {}}):
        body = {"role": "s01", "provider": "spark", "question": CASES["T04"][1]}
        with patch("spark.urlopen", fake_api), patch("app.execute") as execute_mock:
            connection = client.post("/api/model/connection", json={"provider": "spark", "key": fixture_password})
            result = client.post("/api/generate", json=body)
            assert connection.status_code == 200 and connection.json["verified"]
            assert result.status_code == 200 and result.json["provider"] == "spark"
            assert result.json["model"] == SPARK_MODEL_ID and result.json["sql"] == generated
            assert result.json["validation_error"] is None
            assert result.json["prompt"][0]["role"] == "user"
            assert fixture_password.encode() not in connection.data + result.data
            assert client.get("/api/model?provider=glm").json["verified"] is False
            execute_mock.assert_not_called()

        denied = io.BytesIO(b'{"error":{"message":"AppIdNoAuthError","code":"11200"}}')
        with patch("spark.urlopen", side_effect=HTTPError(SPARK_API_URL, 500, "denied", {}, denied)):
            result = client.post("/api/generate", json=body)
            assert result.status_code == 403 and result.json["provider_code"] == "11200"



def verify_openrouter_integration():
    sql = replay_sql("T04")
    fixture_key = "openrouter-local-verification"
    routed_model = "fixture/example-free-model:free"

    def fake_api(request, timeout):
        assert request.full_url == OPENROUTER_API_URL and timeout == 45
        assert request.get_header("Authorization") == f"Bearer {fixture_key}"
        body = json.loads(request.data)
        assert body["model"] == OPENROUTER_MODEL_ID and body["stream"] is False
        assert body["reasoning"] == {"enabled": False, "exclude": True}
        assert "选完最新记录" in body["messages"][0]["content"]
        assert body["messages"][1]["content"] == CASES["T04"][1]
        response = {"model": routed_model, "id": "openrouter-verification", "choices": [{"message": {"content": sql}}]}
        return io.BytesIO(json.dumps(response).encode())

    with app.test_client() as client, patch.dict(app.config, {"SESSION_MODEL_KEYS": {}, "VERIFIED_MODELS": {}}):
        with patch.dict(os.environ, {"QUERY_MODEL_PROVIDER": "openrouter", "OPENROUTER_API_KEY": fixture_key}):
            status = client.get("/api/model")
            assert status.json["configured"] and status.json["model"] == OPENROUTER_MODEL_ID
            request = {"role": "s01", "question": CASES["T04"][1]}
            with patch("openrouter_client.urlopen", fake_api), patch("app.execute") as execute_mock:
                result = client.post("/api/generate", json=request)
                assert result.status_code == 200 and result.json["provider"] == "openrouter"
                assert result.json["requested_model"] == OPENROUTER_MODEL_ID and result.json["model"] == routed_model
                assert result.json["sql"] == sql and result.json["validation_error"] is None
                assert fixture_key.encode() not in status.data + result.data
                execute_mock.assert_not_called()
            rate_limit = HTTPError(OPENROUTER_API_URL, 429, "rate limit", {}, io.BytesIO(b"{}"))
            with patch("openrouter_client.urlopen", side_effect=rate_limit):
                assert client.post("/api/generate", json=request).status_code == 429



def verify_case2():
    expected = {
        "course": {"D02": "B01", "D04": "B02", "D11": None},
        "extended": {"D03-01-2": "B03-01", "D04-01-2": "B04-01", "DU03": None},
    }
    with app.test_client() as client:
        for role, cases in expected.items():
            for source, batch in cases.items():
                result = client.get(f"/api/associations/{source}?role={role}")
                assert result.status_code == 200 and result.json["proposed_batch_id"] == batch
                assert result.json["paragraph_ids"] and result.json["paragraphs"]
                if not batch:
                    assert "缺少供应商" in result.json["reason"] and len(result.json["candidates"]) > 1
        assert client.get("/api/associations/D02?role=extended").status_code == 404
        assert client.get("/api/associations?role=guest").status_code == 403
        assert client.post("/api/associations/confirm", json={
            "role": "course", "source_ids": ["D11"], "batch_id": "B-NOT-FOUND", "evidence": "构造测试"
        }).status_code == 400

    assert normalize(" f-0001 ") == "F0001"
    assert normalize("F-0001") != normalize("F-1")
    with case2_connection() as connection:
        row = source_rows(connection, ("D03-01-2",))[0]
        # A constructed typo exercises ranking without editing the source snapshot.
        ranked = analyze({**row, "external_code": "f-000I", "batch_id": None}, batch_index("extended"))
        assert ranked["state"] == "pending" and ranked["proposed_batch_id"] is None
        assert ranked["ranking"] and {batch["supplier_id"] for batch in ranked["ranking"]} == {"S03"}
        with connection.cursor() as cursor:
            statement = """INSERT INTO associations (source_id,batch_id,method,evidence)
                           VALUES ('D02','B01','构造测试','事务内验证')
                           ON DUPLICATE KEY UPDATE source_id = associations.source_id"""
            cursor.execute(statement)
            cursor.execute(statement)
            cursor.execute("SELECT COUNT(*) FROM associations WHERE source_id='D02'")
            assert cursor.fetchone()[0] == 1
            try:
                cursor.execute("UPDATE associations SET batch_id='B-NOT-FOUND' WHERE source_id='D02'")
            except pymysql.IntegrityError as error:
                assert error.args[0] == 1452
            else:
                raise AssertionError("Missing foreign-key protection for case 2")
        connection.rollback()


if __name__ == "__main__":
    mysql_version = verify_permissions()
    cases, faulty = verify_public_cases()
    verify_product_views()
    verify_case2()
    verify_model_integration()
    verify_spark_integration()
    verify_openrouter_integration()
    print(json.dumps({
        "snapshot": DATA_VERSION,
        "versions": {"MySQL": mysql_version, **{name: version(name) for name in ("Flask", "PyMySQL", "sqlglot")}},
        "publicCases": cases,
        "teacherReplayRows": faulty,
        "permissions": {
            "visitorDenied": True,
            "uncheckedCandidateDenied": True,
            "writeDeniedByApplicationAndDatabase": True,
            "crossRoleAndRawTablesDeniedByDatabase": True,
            "roleScopesChecked": ["S01", "S01–S02", "S03–S20"],
        },
        "case2": {"publicCases": ["T03", "T11"], "normalizationRankingPermissionsAndConstraints": "passed"},
        "productViews": {"workbenchNoPublicFixtures": True, "batchLedgerAndDetail": True},
        "openrouter": {"model": OPENROUTER_MODEL_ID, "endpoint": OPENROUTER_API_URL, "mockResponseIntegration": "passed"},
        "spark": {"model": SPARK_MODEL_ID, "endpoint": SPARK_API_URL, "mockResponseIntegration": "passed"},
        "glm": {"model": MODEL_ID, "endpoint": API_URL, "mockResponseIntegration": "passed", "liveAPI": "not tested"},
    }, ensure_ascii=False, indent=2))
