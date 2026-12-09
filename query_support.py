"""Deterministic clarification and a reference for the documented latest-reinspection task.

This does not translate arbitrary questions or replace the model candidate.
Candidate SQL is executed only after the user confirms review in /api/run.
"""
import re
from datetime import date

MONTH = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])\s*月")
YEAR_MONTH = re.compile(r"(?<!\d)(20\d{2})\s*(?:年|[-/])\s*(1[0-2]|0?[1-9])(?:\s*月)?(?!\d)")


def normalize_month(question):
    for word, year in (("今年的", date.today().year), ("去年的", date.today().year-1),
                       ("今年", date.today().year), ("去年", date.today().year-1)):
        question = question.replace(word, " " + str(year) + "年")
    for n, name in reversed(list(enumerate(("一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二"), 1))):
        question = question.replace(name + "月", str(n) + "月")
    return question


def clarify(question):
    question = normalize_month(question)
    if MONTH.search(question) and not YEAR_MONTH.search(question):
        return "你指的是哪一年的这个月份？请补上年份，例如“2026年11月”。"
    if re.search(r"这(?:个|一)?批|该批|它的", question) and not re.search(r"(?<![A-Z0-9])B\d{2}(?:-\d+)*(?![A-Z0-9])", question, re.I):
        return "你要查看哪个批次？请补充内部批次编号，或从批次台账打开该批次后继续。"
    return None


def access_hint(question, suppliers, batches, scope_label):
    """Only compare supplied identifiers with the caller's visible master data.

    Unknown and inaccessible targets share a message; never look in another role.
    """
    requested_suppliers = set(re.findall(r"(?<![A-Z0-9])S\d{2}(?![A-Z0-9])", question.upper()))
    requested_batches = set(re.findall(r"(?<![A-Z0-9])B\d{2}(?:-\d+)*(?![A-Z0-9])", question.upper()))
    if requested_suppliers - set(suppliers) or requested_batches - set(batches):
        return (f"当前角色的可读范围是{scope_label}。问题中的供应商或批次不在当前可见范围，不能据此判断它是否存在或有没有不合格记录。"
                "请切换到有权限的课堂角色，或查询当前角色可见的对象。")
    return None


def latest_scope(question):
    question = normalize_month(question)
    if clarify(question) or re.search(r"统计|多少|数量|历史|每次|所有记录|平均|最高|最低", question):
        return None
    if "复检" not in question or not re.search(r"当前|最新|最后|没过|不合格|未通过|不过关", question):
        return None
    # Only this task family has a frozen baseline. Other questions still use reviewed SQL.
    if re.search(r"是否|有没有|合格率|番茄|蔬菜|水果|大于|小于", question):
        return None
    if re.search(r"S\d{2}\s*(?:至|到|[-–—~])\s*S?\d{2}", question, re.I):
        return None
    months = list(YEAR_MONTH.finditer(question))
    if len(months) > 1:
        return None
    suppliers = sorted(set(re.findall(r"(?<![A-Z0-9])S\d{2}(?![A-Z0-9])", question.upper())))
    # Do not compare a filtered/named-supplier question to an all-supplier baseline.
    if not suppliers and "供应商" in question and not re.search(r"各供应商|所有供应商|全部供应商|可见供应商|授权", question):
        return None
    if not months and re.search(r"上月|上个月|本月|这个月|最近|上周|本周|年度|季度|[一二三四五六七八九十\d]+日", question):
        return None
    scope = {"from_date": None, "to_date": None,
             "suppliers": suppliers,
             "batches": sorted(set(re.findall(r"(?<![A-Z0-9])B\d{2}(?:-\d+)*(?![A-Z0-9])", question.upper()))),
             "failing_only": bool(re.search(r"不合格|没过|未通过|不过关", question))}
    if months:
        year, month = map(int, months[0].groups())
        scope.update(from_date=f"{year:04d}-{month:02d}-01",
                     to_date=f"{year + (month == 12):04d}-{month % 12 + 1:02d}-01")
    return scope


def baseline(scope):
    # Values come exclusively from digit-only identifier/date parsers above.
    clauses = ["i.stage = '复检'", "i.confirmation_status = '已确认'"]
    if scope["from_date"]:
        clauses += [f"i.inspection_date >= '{scope['from_date']}'", f"i.inspection_date < '{scope['to_date']}'"]
    for key, column in (("suppliers", "b.supplier_id"), ("batches", "i.batch_id")):
        if scope[key]:
            clauses.append(column + " IN (" + ",".join("'" + value + "'" for value in scope[key]) + ")")
    return ("WITH ranked AS (SELECT i.batch_id, i.record_id, i.inspection_date, i.decision, i.result_state, "
            "ROW_NUMBER() OVER (PARTITION BY i.batch_id ORDER BY i.inspection_date DESC, i.record_id DESC) AS rn "
            "FROM inspections i JOIN batches b ON i.batch_id=b.batch_id WHERE " + " AND ".join(clauses) + ") "
            "SELECT batch_id,record_id,inspection_date,decision,result_state FROM ranked WHERE rn=1"
            + (" AND decision='不合格'" if scope["failing_only"] else "") + " ORDER BY batch_id")


def compare(actual, reference):
    columns = [c.lower() for c in actual["columns"]]
    if "batch_id" not in columns:
        return {"checked": False, "matches": False, "message": "结果缺少batch_id，无法按批次核对。请保留批次ID和记录ID后重试。"}
    keys = ["batch_id", "record_id"] if "record_id" in columns else ["batch_id"]
    def signature(result):
        names = [c.lower() for c in result["columns"]]
        return sorted(tuple(str(row[names.index(k)]) for k in keys) for row in result["rows"])
    matches = signature(actual) == signature(reference)
    return {"checked": True, "matches": matches, "checked_keys": keys,
            "expected_count": reference["count"], "actual_count": actual["count"],
            "message": ("当前角色可见范围内未找到符合条件的记录，结果与同一快照基线一致；这不代表其他权限范围内也没有记录。" if matches and not actual['count'] else
                        "本次查询结果与同一快照的基线一致。" if matches else
                        "SQL可以执行，但结果与基线不同。请检查日期范围、先取最新复检再筛判定，以及同日记录排序。")
                        + (" 当前只核对批次集合；补充record_id后才能核对选中的检测记录。" if len(keys) == 1 else "")}
