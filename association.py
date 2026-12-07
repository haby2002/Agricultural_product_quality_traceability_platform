"""Case 2 works from the original source list and scoped batch master data."""
from collections import defaultdict
from difflib import SequenceMatcher
from hashlib import sha256
import json
import os
import re

from pymysql.cursors import DictCursor

from lab import LabError, connect_database, database

PAGE_SIZE = 20
STATES = ("confirmed", "ready", "pending")


def case2_connection():
    secret = os.environ["LAB_READER_PASSWORD"]
    password = sha256(f"case2:{secret}".encode()).hexdigest()
    return connect_database("lab_case2", password)


def normalize(value):
    return re.sub(r"[\s-]+", "", value or "").upper()


def batch_index(role):
    with database(role) as connection, connection.cursor(DictCursor) as cursor:
        cursor.execute("SELECT batch_id, supplier_id, external_code FROM batches ORDER BY batch_id")
        batches = cursor.fetchall()
    exact, by_supplier = defaultdict(list), defaultdict(list)
    for batch in batches:
        exact[normalize(batch["external_code"])].append(batch)
        by_supplier[batch["supplier_id"]].append(batch)
    return {b["batch_id"]: b for b in batches}, exact, by_supplier


def source_rows(connection, ids=()):
    where = " WHERE src.source_id IN (" + ", ".join(["%s"] * len(ids)) + ")" if ids else ""
    with connection.cursor(DictCursor) as cursor:
        cursor.execute(
            """SELECT src.*, linked.batch_id, linked.method, linked.evidence,
                      review.source_id AS review_id, review.expected_batch_id, review.evidence AS review_evidence
               FROM sources src
               LEFT JOIN associations linked ON linked.source_id = src.source_id
               LEFT JOIN reviews review ON review.source_id = src.source_id"""
            + where + " ORDER BY src.supplier_hint IS NULL, src.supplier_hint, src.inspection_date DESC, src.source_id",
            ids,
        )
        return cursor.fetchall()


def analyze(source, index):
    authorized, exact, by_supplier = index
    supplier = source["supplier_hint"]
    code = normalize(source["external_code"])
    matching = exact.get(code, []) if code else []
    if supplier and supplier not in by_supplier:
        return None
    if source["batch_id"] and source["batch_id"] not in authorized:
        return None
    if not supplier and not matching and not source["batch_id"]:
        return None

    scoped_exact = [batch for batch in matching if batch["supplier_id"] == supplier]
    proposal = scoped_exact[0]["batch_id"] if len(scoped_exact) == 1 else None
    if not supplier:
        reason = "缺少供应商线索"
        required = "从来源凭证核验供应商或内部批次 ID。"
    elif not code:
        reason = "缺少报告短号"
        required = "从报告核验短号或内部批次 ID。"
    elif len(scoped_exact) > 1:
        reason = "同一供应商内有多个相同短号"
        required = "核验可唯一定位的内部批次 ID。"
    elif not proposal:
        reason = "供应商范围内未找到精确短号"
        required = "核验原短号、来源别名或内部批次 ID。"
    else:
        reason = ""
        required = ""
    pending_candidates = scoped_exact if supplier else matching
    ranking = []
    if supplier and code and not proposal:
        for batch in by_supplier[supplier]:
            similarity = SequenceMatcher(None, code, normalize(batch["external_code"]), autojunk=False).ratio()
            if similarity > 0:
                ranking.append({**batch, "score": round(similarity, 3)})
        ranking.sort(key=lambda item: (-item["score"], item["batch_id"]))
        ranking = ranking[:5]
    baseline = matching[0]["batch_id"] if len(matching) == 1 else None
    reviewed = bool(source["review_id"]) and (
        not source["expected_batch_id"] or source["expected_batch_id"] in authorized
    )
    expected = source["expected_batch_id"] if reviewed else None

    def measure(batch_id):
        if not reviewed:
            return "未标注"
        if not batch_id:
            return "漏关联" if expected else "合理待核"
        return "正确关联" if batch_id == expected else "错挂"

    chosen = source["batch_id"]
    ranked_position = next((i for i, batch in enumerate(ranking, 1) if batch["batch_id"] == expected), None)
    return {
        "source_id": source["source_id"], "report_id": source["report_id"],
        "paragraph_ids": json.loads(source["paragraph_ids"]), "supplier_hint": supplier,
        "external_code": source["external_code"], "normalized_code": code,
        "inspection_date": source["inspection_date"].isoformat(), "stage": source["stage"],
        "inspection_status": source["inspection_status"], "proposed_batch_id": proposal,
        "batch_id": chosen, "method": source["method"], "evidence": source["evidence"],
        "state": "confirmed" if chosen else "ready" if proposal else "pending",
        "reason": reason, "required_evidence": required,
        "candidates": pending_candidates, "ranking": ranking,
        "review": {"batch_id": expected, "evidence": source["review_evidence"]} if reviewed else None,
        "comparison": [
            {"name": "仅短号唯一", "batch_id": baseline, "outcome": measure(baseline)},
            {"name": "供应商及标准短号", "batch_id": proposal, "outcome": measure(proposal)},
            {"name": "受约束相似度排序", "batch_id": proposal, "outcome": measure(proposal),
             "top_candidate": ranking[0]["batch_id"] if ranking else None, "reference_rank": ranked_position},
        ],
    }


def visible_sources(role, keyword="", state=""):
    index = batch_index(role)
    with case2_connection() as connection:
        sources = source_rows(connection)
    keyword = keyword.casefold()
    results = []
    for source in sources:
        if keyword and not any(keyword in str(source[key] or "").casefold()
                               for key in ("source_id", "report_id", "supplier_hint", "external_code", "batch_id")):
            continue
        item = analyze(source, index)
        if item and (not state or item["state"] == state):
            results.append(item)
    return results


def source_detail(role, source_id):
    index = batch_index(role)
    with case2_connection() as connection:
        rows = source_rows(connection, (source_id,))
        item = analyze(rows[0], index) if rows else None
        if item:
            with connection.cursor(DictCursor) as cursor:
                cursor.execute(
                    "SELECT paragraph_id, content FROM paragraphs WHERE report_id = %s ORDER BY paragraph_id",
                    (item["report_id"],),
                )
                item["paragraphs"] = cursor.fetchall()
    return item


def confirm_sources(role, ids, verified_batch_id="", evidence=""):
    index = batch_index(role)
    authorized, exact, _ = index
    if verified_batch_id and (len(ids) != 1 or not evidence or verified_batch_id not in authorized):
        raise LabError("请填写本角色范围内已核验的内部批次 ID 和凭证说明。")
    with case2_connection() as connection:
        source_by_id = {row["source_id"]: row for row in source_rows(connection, ids)}
        chosen = []
        for source_id in sorted(ids):
            row = source_by_id.get(source_id)
            item = analyze(row, index) if row else None
            if not item:
                raise LabError("当前范围内没有找到所选来源。")
            if verified_batch_id:
                batch = authorized[verified_batch_id]
                supplier = item["supplier_hint"]
                if supplier and supplier != batch["supplier_id"]:
                    raise LabError("所填批次与来源的供应商线索冲突，请保留待核。")
                matches = exact.get(item["normalized_code"], [])
                same_supplier = [match["batch_id"] for match in matches if match["supplier_id"] == batch["supplier_id"]]
                if same_supplier and verified_batch_id not in same_supplier:
                    raise LabError("所填批次与来源短号的精确匹配冲突，请保留待核。")
                chosen.append((source_id, verified_batch_id, "内部批次 ID 核验", evidence))
            else:
                batch_id = item["batch_id"] or item["proposed_batch_id"]
                if not batch_id:
                    raise LabError(f"{source_id} 缺少唯一关联依据，请逐条复核。")
                proof = f"{item['report_id']} 的供应商 {item['supplier_hint']} 和标准化短号 {item['normalized_code']} 唯一匹配。"
                chosen.append((source_id, batch_id, "供应商及短号精确匹配", proof))
        with connection.cursor() as cursor:
            for source_id, batch_id, method, proof in chosen:
                cursor.execute(
                    """INSERT INTO associations (source_id, batch_id, method, evidence) VALUES (%s,%s,%s,%s)
                       ON DUPLICATE KEY UPDATE source_id = associations.source_id""",
                    (source_id, batch_id, method, proof),
                )
                cursor.execute("SELECT batch_id FROM associations WHERE source_id = %s FOR UPDATE", (source_id,))
                if cursor.fetchone()[0] != batch_id:
                    raise LabError(f"{source_id} 已关联至其他批次，请重新加载。")
        connection.commit()
    return [{"source_id": source_id, "batch_id": batch_id} for source_id, batch_id, _, _ in chosen]


def save_review(role, source_id, batch_id, evidence):
    index = batch_index(role)
    if batch_id and batch_id not in index[0]:
        raise LabError("人工参照应使用当前可见的内部批次 ID。")
    with case2_connection() as connection:
        rows = source_rows(connection, (source_id,))
        if not rows or analyze(rows[0], index) is None:
            raise LabError("当前范围内没有找到该来源。")
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO reviews (source_id, expected_batch_id, evidence) VALUES (%s,%s,%s) AS new
                   ON DUPLICATE KEY UPDATE expected_batch_id = new.expected_batch_id, evidence = new.evidence""",
                (source_id, batch_id or None, evidence),
            )
        connection.commit()
