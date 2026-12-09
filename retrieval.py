"""Case 4. MySQL scopes the batches, pgvector ranks the authorized report paragraphs."""
from contextlib import closing
from hashlib import sha256
import json
import math
import os
import re
from time import perf_counter
from urllib.error import URLError
from urllib.request import Request, urlopen

from pg8000 import dbapi as pg

from lab import DATA_VERSION, ROOT, LabError, database

CORPUS = ROOT / "data/case4-corpus.jsonl"
CORPUS_HASH = sha256(CORPUS.read_bytes()).hexdigest()
MODEL = os.getenv("OLLAMA_EMBED_MODEL", "bge-m3:latest")
DIMENSIONS = 1024
TOP_K = 5
FIELDS = "paragraph_id, report_id, record_id, batch_id, supplier_id, report_date, stage, status, content"
RULE = "拉丁词项（含连字符）及连续汉字的相邻二字词项，按命中词项数排序。"
TERM = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*|[\u3400-\u9fff]+")
NEGATED = re.compile(r"(?:未|没有|并未|不)(?:发现|检出)?(?:超出|超过|超限|高于)")
ARCHIVE = re.compile(r"归档|编号核对|登记留存")


class RetrievalUnavailable(RuntimeError):
    pass


def vector_db():
    password = os.getenv("LAB_VECTOR_PASSWORD")
    if not password:
        raise RetrievalUnavailable("请运行项目启动脚本初始化 PostgreSQL 配置。")
    return pg.connect(
        user="trace_vector", database="trace_vectors", password=password,
        host=os.getenv("LAB_VECTOR_HOST", "127.0.0.1"),
        port=int(os.getenv("LAB_VECTOR_PORT", "35432")), timeout=8,
    )


def ollama(path, body=None, timeout=35):
    target = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    request = Request(target, data, {"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except (URLError, OSError, ValueError) as error:
        raise RetrievalUnavailable("无法调用本地 Ollama，请确认服务已启动且已安装 BGE-M3。") from error


def model_digest():
    models = ollama("/api/tags").get("models", [])
    expected = MODEL if ":" in MODEL else MODEL + ":latest"
    item = next((m for m in models if m.get("name") == expected), None)
    if not item or not item.get("digest"):
        raise RetrievalUnavailable(f"当前连接的Ollama未发现{MODEL}。请检查是否误连到另一套Ollama（如Windows版与Docker版同时启动）；若确实未安装，再拉取模型。")
    return item["digest"]


def embed(texts, timeout=60):
    result = ollama("/api/embed", {
        "model": MODEL, "input": texts, "truncate": False, "keep_alive": "15m",
    }, timeout=timeout).get("embeddings", [])
    if len(result) != len(texts) or any(
        len(vector) != DIMENSIONS or not all(math.isfinite(value) for value in vector) or not any(vector)
        for vector in result
    ):
        raise RetrievalUnavailable("Ollama 返回了无效的 BGE-M3 向量。")
    return [json.dumps(vector, separators=(",", ":"), allow_nan=False) for vector in result]


def rows(cursor):
    names = [field[0] for field in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def batches_for(role):
    with database(role) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT batch_id FROM batches ORDER BY batch_id")
        return [row[0] for row in cursor.fetchall()]


def version_info(cursor):
    cursor.execute(
        """SELECT index_id, model, model_digest, expected_count, indexed_at
           FROM case4_indexes WHERE corpus_hash = %s AND model = %s
           ORDER BY indexed_at DESC NULLS LAST LIMIT 1""", (CORPUS_HASH, MODEL),
    )
    info = rows(cursor)
    if not info:
        return None
    index = info[0]
    if index["indexed_at"] is not None:
        index["indexed_at"] = index["indexed_at"].isoformat()
    return index


def status(role):
    authorized = batches_for(role)
    with closing(vector_db()) as connection, closing(connection.cursor()) as cursor:
        try:
            info = version_info(cursor)
        except pg.DatabaseError as error:
            if error.args[0].get("C") != "42P01":
                raise
            info = None
        if info and info["indexed_at"] is None:
            cursor.execute("SELECT COUNT(*) FROM case4_paragraphs WHERE index_id = %s", (info["index_id"],))
            info["indexed_count"] = cursor.fetchone()[0]
    return {"batches": authorized, "index": info, "model": MODEL, "top_k": TOP_K}


def terms(text):
    result = set()
    for word in TERM.findall(text.lower()):
        if word[0].isascii() or len(word) == 1:
            result.add(word)
        else:
            result.update(word[i:i + 2] for i in range(len(word) - 1))
    return result


def matches_range(row, scope):
    return ((not scope["batch_id"] or row["batch_id"] == scope["batch_id"])
            and (not scope["from_date"] or row["report_date"] >= scope["from_date"])
            and (not scope["to_date"] or row["report_date"] < scope["to_date"])
            and (not scope["stage"] or row["stage"] == scope["stage"])
            and (not scope["status"] or row["status"] == scope["status"]))


def flag_content(content):
    if NEGATED.search(content):
        return "含否定表述"
    if ARCHIVE.search(content):
        return "可能是归档段"
    return ""


def with_metrics(items, count, scope, elapsed):
    for position, row in enumerate(items, 1):
        row["rank"] = position
        row["report_date"] = row["report_date"].isoformat()
        row["scope_match"] = matches_range(row, scope)
        row["note"] = flag_content(row["content"])
    return {
        "candidate_count": count, "returned_count": len(items),
        "scope_hits": sum(row["scope_match"] for row in items),
        "unauthorized_count": 0, "elapsed_ms": round(elapsed * 1000, 1), "results": items,
    }


def scoped_where(index_id, allowed, scope=None):
    where = ["index_id = %s", "batch_id = ANY(%s::text[])"]
    values = [index_id, allowed]
    if scope:
        for name, column, op in (
            ("batch_id", "batch_id", "="), ("from_date", "report_date", ">="),
            ("to_date", "report_date", "<"), ("stage", "stage", "="), ("status", "status", "="),
        ):
            if scope[name]:
                where.append(f"{column} {op} %s")
                values.append(scope[name])
    return " AND ".join(where), values


def count(cursor, where, parameters):
    cursor.execute(f"SELECT COUNT(*) FROM case4_paragraphs WHERE {where}", parameters)
    return cursor.fetchone()[0]


def ranked(cursor, where, parameters, query_vector):
    cursor.execute(
        f"""WITH allowed_paragraphs AS MATERIALIZED (
                SELECT {FIELDS}, embedding FROM case4_paragraphs WHERE {where}
            )
            SELECT {FIELDS}, 1 - (embedding <=> %s::vector) AS score
            FROM allowed_paragraphs ORDER BY score DESC, paragraph_id COLLATE "C" LIMIT %s""",
        [*parameters, query_vector, TOP_K],
    )
    return rows(cursor)


def search(role, question, scope, comparison):
    begin = perf_counter()
    allowed = batches_for(role)
    output = {"scope": scope, "top_k": TOP_K, "keyword_rule": RULE, "data_version": DATA_VERSION, "methods": {}}
    if not allowed or (scope["batch_id"] and scope["batch_id"] not in allowed):
        output["authorized_count"] = 0
        for method in ("C", "A", "B") if comparison else ("C",):
            output["methods"][method] = with_metrics([], 0, scope, perf_counter() - begin)
        return output
    with closing(vector_db()) as connection, closing(connection.cursor()) as cursor:
        try:
            index = version_info(cursor)
        except pg.DatabaseError as error:
            if error.args[0].get("C") != "42P01":
                raise
            index = None
        if not index or not index["indexed_at"]:
            raise RetrievalUnavailable("报告向量索引尚未完成。请运行案例四索引脚本。")
        output["index"] = index
        a_where, a_params = scoped_where(index["index_id"], allowed)
        c_where, c_params = scoped_where(index["index_id"], allowed, scope)
        authorized = count(cursor, a_where, a_params)
        candidate_count = count(cursor, c_where, c_params)
        output["authorized_count"] = authorized
        common = perf_counter() - begin
        if comparison:
            mark = perf_counter()
            cursor.execute(f"SELECT {FIELDS} FROM case4_paragraphs WHERE {a_where}", a_params)
            query_terms = terms(question)
            hits = [{**row, "score": len(query_terms & terms(row["content"]))} for row in rows(cursor)]
            selected = sorted((row for row in hits if row["score"]), key=lambda row: (-row["score"], row["paragraph_id"]))
            output["methods"]["A"] = with_metrics(selected[:TOP_K], authorized, scope, common + perf_counter() - mark)
        query_vector = None
        embedding_time = 0
        if candidate_count or (comparison and authorized):
            mark = perf_counter()
            if model_digest() != index["model_digest"]:
                raise RetrievalUnavailable("当前 BGE-M3 版本与索引不同，请重新构建案例四索引。")
            query_vector = embed([question], timeout=120)[0]
            embedding_time = perf_counter() - mark
        mark = perf_counter()
        if comparison:
            items = ranked(cursor, a_where, a_params, query_vector) if authorized else []
            output["methods"]["B"] = with_metrics(items, authorized, scope, common + embedding_time + perf_counter() - mark)
        mark = perf_counter()
        items = ranked(cursor, c_where, c_params, query_vector) if candidate_count else []
        output["methods"]["C"] = with_metrics(items, candidate_count, scope,
                                              common + (embedding_time if candidate_count else 0) + perf_counter() - mark)
    return output


def evidence_for_record(role, record, question):
    """Rank only paragraphs belonging to the exact authorized inspection, never a nearby report."""
    allowed = batches_for(role)
    if record["batch_id"] not in allowed:
        return []
    with closing(vector_db()) as connection, closing(connection.cursor()) as cursor:
        info = version_info(cursor)
        if not info or not info["indexed_at"]:
            raise RetrievalUnavailable("报告向量索引尚未完成。请运行案例四索引脚本。")
        scope = {"batch_id": record["batch_id"], "from_date": "", "to_date": "",
                 "stage": record["stage"], "status": record["confirmation_status"]}
        where, params = scoped_where(info["index_id"], allowed, scope)
        where += " AND record_id = %s AND report_date = %s AND report_id = %s"
        params.extend([record["record_id"], record["inspection_date"], record.get("report_id", "")])
        if not count(cursor, where, params):
            return []
        if model_digest() != info["model_digest"]:
            raise RetrievalUnavailable("当前 BGE-M3 版本与索引不同，请重新构建案例四索引。")
        vector = embed([question], timeout=120)[0]
        return ranked(cursor, where, params, vector)

