"""One-time or incremental BGE-M3 index build for the bundled verified paragraph snapshot."""
from contextlib import closing
from hashlib import sha256
import argparse
import json
from time import perf_counter

from retrieval import CORPUS, CORPUS_HASH, FIELDS, MODEL, embed, model_digest, vector_db

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS case4_indexes (
    index_id text PRIMARY KEY, corpus_hash text NOT NULL, model text NOT NULL,
    model_digest text NOT NULL, expected_count integer NOT NULL, indexed_at timestamptz
);
CREATE TABLE IF NOT EXISTS case4_paragraphs (
    index_id text NOT NULL REFERENCES case4_indexes(index_id), paragraph_id text NOT NULL,
    report_id text NOT NULL, record_id text NOT NULL, batch_id text NOT NULL, supplier_id text NOT NULL,
    report_date date NOT NULL, stage text NOT NULL, status text NOT NULL, content text NOT NULL,
    embedding vector(1024) NOT NULL, PRIMARY KEY(index_id, paragraph_id)
);
CREATE INDEX IF NOT EXISTS case4_paragraph_scope ON case4_paragraphs (index_id, batch_id, report_date, stage, status);
"""


def build(batch_size):
    begin = perf_counter()
    digest = model_digest()
    index_id = sha256(f"{CORPUS_HASH}:{MODEL}:{digest}".encode()).hexdigest()
    all_rows = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines()]
    fields = FIELDS.split(", ")
    with closing(vector_db()) as database, closing(database.cursor()) as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(410204)")
        if not cursor.fetchone()[0]:
            raise SystemExit("Another case 4 index build is running.")
        cursor.execute(SCHEMA)
        cursor.execute("""INSERT INTO case4_indexes (index_id, corpus_hash, model, model_digest, expected_count)
                          VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                       (index_id, CORPUS_HASH, MODEL, digest, len(all_rows)))
        cursor.execute("SELECT paragraph_id, content, embedding::text FROM case4_paragraphs WHERE index_id = %s",
                       (index_id,))
        saved = cursor.fetchall()
        cached = {content: vector for _, content, vector in saved}
        done = {paragraph for paragraph, _, _ in saved}
        database.commit()
        pending = [row for row in all_rows if row["paragraph_id"] not in done]
        print(f"{MODEL} ({digest[:12]}) | {len(done)}/{len(all_rows)} indexed", flush=True)
        for offset in range(0, len(pending), batch_size):
            batch = pending[offset:offset + batch_size]
            texts = list(dict.fromkeys(row["content"] for row in batch if row["content"] not in cached))
            if texts:
                cached.update(zip(texts, embed(texts, timeout=180)))
            values = [(index_id, *(row[field] for field in fields), cached[row["content"]]) for row in batch]
            cursor.executemany(
                f"INSERT INTO case4_paragraphs (index_id,{FIELDS},embedding) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector) ON CONFLICT DO NOTHING", values,
            )
            database.commit()
            print(f"{len(done) + offset + len(batch)}/{len(all_rows)} indexed", flush=True)
        cursor.execute("SELECT COUNT(*) FROM case4_paragraphs WHERE index_id=%s", (index_id,))
        if cursor.fetchone()[0] != len(all_rows):
            raise SystemExit("The stored index count differs from the corpus.")
        cursor.execute("UPDATE case4_indexes SET indexed_at=COALESCE(indexed_at, now()) WHERE index_id=%s", (index_id,))
        database.commit()
    print(f"Ready in {perf_counter() - begin:.1f}s", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-size", type=int, choices=(8, 16, 32, 48, 64), default=32)
    build(parser.parse_args().batch_size)

