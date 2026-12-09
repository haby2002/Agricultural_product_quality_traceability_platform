from datetime import date
from pathlib import Path
import os

from dotenv import load_dotenv
import pymysql
from sqlglot import exp, parse
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
DATA_VERSION = (ROOT / "data/version.txt").read_text(encoding="utf-8").strip()

ROLES = {
    "s01": ("A 组核验员", "仅 S01", "lab_s01"),
    "course": ("课程审核员", "S01、S02", "lab_course"),
    "extended": ("扩展教学审核员", "S03–S20", "lab_extended"),
    "guest": ("访客", "无查询权限", None),
}
SCHEMA = """suppliers(supplier_id 主键, name)
batches(batch_id 内部批次主键, supplier_id 外键, external_code 外部短号, category)
inspections(record_id 主键, batch_id 外键, inspection_date DATE, stage, confirmation_status, result_state, decision 可空, value_mg_kg 可空)
连接：suppliers.supplier_id = batches.supplier_id；batches.batch_id = inspections.batch_id。
"""
RULES = """三个视图都已按角色限制范围，inspections 只含已确认且已关联的记录。
普通历史或统计查询按用户要求使用对应阶段。询问当前或最新复检判定时，按以下顺序：
先限定供应商及指定月份的日期范围，只选 stage = '复检' 且 confirmation_status = '已确认'。
月份用左闭右开区间，从当月第一天到下月第一天；未指定月份的当前查询按全时段选最新，只有月份而没有年份时请澄清。
按内部 batch_id 分组，取 inspection_date 最新一条，同日取 record_id 字典序较大者。
选完最新记录才根据该记录的 decision 筛合格或不合格。
未检出且 decision IS NULL 的记录可成为最新记录，不能回退；不用初检代替复检，也不重新计算判定。
逐批复核返回所选记录，允许合格和空判定。默认每批最多一条，保留 batch_id、record_id、inspection_date、decision。
"""
ALLOWED_RELATIONS = {"suppliers", "batches", "inspections"}
SQL_SCHEMA = {
    "suppliers": {"supplier_id": "VARCHAR", "name": "VARCHAR"},
    "batches": {"batch_id": "VARCHAR", "supplier_id": "VARCHAR", "external_code": "VARCHAR", "category": "VARCHAR"},
    "inspections": {"record_id": "VARCHAR", "report_id": "VARCHAR", "item": "VARCHAR", "batch_id": "VARCHAR",
                    "inspection_date": "DATE", "stage": "VARCHAR", "confirmation_status": "VARCHAR",
                    "result_state": "VARCHAR", "decision": "VARCHAR", "value_mg_kg": "DECIMAL"},
}
ALLOWED_FUNCTIONS = {
    "AVG", "CAST", "COALESCE", "CONCAT", "COUNT", "DATE", "DATE_ADD",
    "DATE_FORMAT", "DAY", "EXTRACT", "IF", "IFNULL", "LOWER", "MAX", "MIN",
    "MONTH", "RANK", "ROW_NUMBER", "SUM", "TRIM", "UPPER", "YEAR", "TIME_TO_STR", "EXISTS", "CURRENT_DATE",
}
ROW_LIMIT = 500


class LabError(ValueError):
    pass


def database(role):
    account = ROLES[role][2]
    if account is None:
        raise LabError("访客没有查询权限。")
    return connect_database(account, os.environ["LAB_READER_PASSWORD"])


def connect_database(account, password):
    return pymysql.connect(
        host=os.getenv("LAB_DB_HOST", "127.0.0.1"),
        port=int(os.getenv("LAB_DB_PORT", "33306")),
        user=account,
        password=password,
        database=account,
        charset="utf8mb4",
        ssl={"check_hostname": False},
        connect_timeout=5,
        read_timeout=6,
        write_timeout=5,
    )


def verify_sql(source, row_limit=ROW_LIMIT):
    if not source.strip() or len(source) > 16000:
        raise LabError("请输入一条查询，长度不超过 16000 字符。")
    if any(marker in source for marker in ("/*!", "/*+", "\0")):
        raise LabError("教学执行器不接受可执行注释或优化器提示。")
    try:
        statements = [node for node in parse(source, read="mysql") if node and not isinstance(node, exp.Semicolon)]
        if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
            raise LabError("只允许单条 SELECT 查询，支持非递归 CTE。")
        statement = statements[0]
        for node in statement.walk():
            if isinstance(node, (exp.Into, exp.Lock, exp.Parameter, exp.SessionParameter)):
                raise LabError("查询须为只读，并仅使用教学视图中的数据。")
            if isinstance(node, exp.With) and node.args.get("recursive"):
                raise LabError("小样仅支持非递归 CTE。")
            if isinstance(node, exp.Table) and (node.catalog or node.db or not isinstance(node.this, exp.Identifier)):
                raise LabError("仅可使用未加库名前缀的教学视图。")
            if isinstance(node, exp.Func):
                name = node.name.upper() if isinstance(node, exp.Anonymous) else node.sql_name()
                if name not in ALLOWED_FUNCTIONS and not isinstance(node, (exp.Case, exp.Connector)):
                    raise LabError(f"教学执行器暂未开放函数 {name}。")
        used_relations = set()
        for scope in traverse_scope(statement):
            for _, (_, source_table) in scope.selected_sources.items():
                if isinstance(source_table, exp.Table):
                    used_relations.add(source_table.name.lower())
        if not used_relations or not used_relations <= ALLOWED_RELATIONS:
            raise LabError("查询只可访问 suppliers、batches 和 inspections 教学视图。")
        try:
            # Validate a copy. Keep the submitted/model SQL unchanged for audit and review.
            qualify(statement.copy(), dialect="mysql", schema=SQL_SCHEMA, validate_qualify_columns=True)
        except OptimizeError as error:
            raise LabError("候选SQL的字段或别名与教学表结构不符：" + str(error)
                           + "。请核对字段所属表；供应商编号在batches或suppliers中，不能直接从inspections取。") from error
        limit = statement.args.get("limit")
        if limit is not None:
            size = limit.expression
            if not isinstance(size, exp.Literal) or not size.is_int:
                raise LabError("LIMIT 必须是非负整数。")
        if limit is None or int(limit.expression.this) > row_limit + 1:
            statement.limit(row_limit + 1, copy=False)
        return statement.sql(dialect="mysql", comments=False)
    except SqlglotError as exc:
        raise LabError("SQL 解析失败，请检查语句结构。") from exc


def execute(role, sql):
    executable = verify_sql(sql)
    with database(role) as connection, connection.cursor() as cursor:
        cursor.execute("SET SESSION MAX_EXECUTION_TIME = 3000")
        cursor.execute("START TRANSACTION READ ONLY")
        cursor.execute(executable)
        columns = [field[0] for field in cursor.description]
        rows = cursor.fetchmany(ROW_LIMIT + 1)
        if len(rows) > ROW_LIMIT:
            raise LabError("结果超过 500 行，请缩小查询范围后重试。")
    formatted = [[value.isoformat() if isinstance(value, date) else value for value in row] for row in rows]
    return {"columns": columns, "rows": formatted, "count": len(rows)}
