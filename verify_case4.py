"""Run case 4 checks against the real local BGE-M3 index."""
import json
from unittest.mock import patch

from app import app
from retrieval import DIMENSIONS, MODEL


def verify():
    base = dict(from_date="2026-11-01", to_date="2026-12-01", stage="复检", status="已确认", comparison=True)
    standard = {
        "T05": (dict(base, role="course", batch_id="B01", question="找 X-01 超出允许值的复检段落"),
                {"P02-01", "P03-01", "P03-02"}),
        "T14": (dict(base, role="extended", batch_id="B03-05", question="查超限的已确认复检依据"),
                {"P03-05-2-01", "P03-05-2-02"}),
    }

    def results(client, payload):
        answer = client.post("/api/retrieval/search", json=payload)
        if not answer.is_json or answer.status_code != 200:
            raise AssertionError(answer.json if answer.is_json else answer.status_code)
        return answer.json

    report = {"model": MODEL, "dimensions": DIMENSIONS, "publicCases": {}}
    with app.test_client() as client:
        for code, (payload, expected) in standard.items():
            answer = results(client, payload)
            methods = answer["methods"]
            assert set(methods) == {"A", "B", "C"}
            assert methods["A"]["candidate_count"] == methods["B"]["candidate_count"] == answer["authorized_count"]
            selected = methods["C"]["results"]
            assert {row["paragraph_id"] for row in selected} == expected
            for row in selected:
                assert row["scope_match"] and row["batch_id"] == payload["batch_id"]
                assert row["status"] == "已确认" and row["stage"] == "复检"
                assert row["report_id"] and row["record_id"] and row["content"]
            assert any(row["note"] == "可能是归档段" for row in selected)
            assert any(not row["scope_match"] for row in methods["B"]["results"])
            allowed = {"S01", "S02"} if payload["role"] == "course" else {f"S{i:02d}" for i in range(3, 21)}
            assert all(row["supplier_id"] in allowed for method in methods.values() for row in method["results"])
            both = {row["paragraph_id"]: row["score"] for row in methods["B"]["results"]}
            assert all(abs(row["score"] - both[row["paragraph_id"]]) < 1e-6
                       for row in selected if row["paragraph_id"] in both)
            report["index"] = answer["index"]
            report["publicCases"][code] = {"scope": answer["scope"], "query": payload["question"], "methods": methods}

        boundary = dict(standard["T14"][0], comparison=False, from_date="2026-11-12", to_date="2026-11-13")
        assert results(client, boundary)["methods"]["C"]["returned_count"] == 2
        with patch("retrieval.embed") as embed, patch("retrieval.model_digest") as tags:
            no_match = results(client, dict(boundary, from_date="2026-11-11", to_date="2026-11-12"))
            assert no_match["methods"]["C"]["returned_count"] == 0
            forbidden = results(client, dict(standard["T14"][0], role="s01"))
            absent = results(client, dict(standard["T14"][0], role="s01", batch_id="B-NOT-FOUND"))
            assert all(v["candidate_count"] == 0 and not v["results"] for v in forbidden["methods"].values())
            assert all(v["candidate_count"] == 0 and not v["results"] for v in absent["methods"].values())
            guest = client.post("/api/retrieval/search", json=dict(standard["T14"][0], role="guest"))
            assert guest.status_code == 403
            embed.assert_not_called()
            tags.assert_not_called()
        invalid = client.post("/api/retrieval/search", json=dict(boundary, to_date="2026-11-12"))
        assert invalid.status_code == 400
    report["boundaryAndAuthorization"] = "verified without sending an unauthorized or empty query to Ollama"
    return report


if __name__ == "__main__":
    print(json.dumps(verify(), ensure_ascii=False, indent=2))

