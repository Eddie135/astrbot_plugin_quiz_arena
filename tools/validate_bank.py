"""题库校验脚本（纯标准库，任何人都能跑）。

用法：
    python tools/validate_bank.py data/banks/my_bank.json
    python tools/validate_bank.py data/banks/*.json        # 多个文件时自动附带跨库查重

会检查：
- 题库字段 id / name / questions（id 仅英文字母/数字/下划线/短横线，1–40 位）
- 文件 ≤ 2 MB、题数 ≤ 2000（与 WebUI 自定义上传限制一致）
- 题目字段：question 非空、options 2–8 个且不重复、answer 合法（索引或字母）、difficulty 1-4
- 题库内题干重复、id 重复
- 统计数据（题数、难度分布、来源分布）

退出码：0 全部通过；1 有错误。
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

LETTERS = "ABCDEFGH"
BANK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_QUESTIONS = 2000


def validate_file(path: Path) -> tuple[list[str], list[str], dict]:
    errors: list[str] = []
    warnings: list[str] = []

    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            errors.append(f"文件大小 {path.stat().st_size} 字节，超过 2 MB 上限（自定义上传会拒绝）")
    except OSError:
        pass
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"无法解析 JSON：{e}"] + errors, [], {}

    if not isinstance(data, dict):
        return ["顶层必须是 JSON 对象"] + errors, [], {}

    bank_id = str(data.get("id") or "").strip()
    if not bank_id:
        errors.append("缺少 id")
    elif not BANK_ID_RE.fullmatch(bank_id):
        errors.append("id 只能包含英文字母、数字、下划线和短横线，长度 1–40，且首字符不能是符号")
    if not str(data.get("name") or "").strip():
        errors.append("缺少 name")

    questions = data.get("questions")
    if not isinstance(questions, list) or not questions:
        return errors + ["缺少 questions 数组或为空"], warnings, {}
    if len(questions) > MAX_QUESTIONS:
        errors.append(f"题数 {len(questions)} 超过上限 {MAX_QUESTIONS} 题")

    seen_questions: dict[str, int] = {}
    seen_ids: dict[str, int] = {}
    diffs: Counter = Counter()
    srcs: Counter = Counter()
    tags: Counter = Counter()

    for i, q in enumerate(questions):
        where = f"第 {i + 1} 题"
        if not isinstance(q, dict):
            errors.append(f"{where}：不是对象")
            continue

        qid = str(q.get("id") or "").strip()
        if qid:
            if qid in seen_ids:
                errors.append(f"{where}：id「{qid}」与第 {seen_ids[qid] + 1} 题重复")
            seen_ids.setdefault(qid, i)
        else:
            warnings.append(f"{where}：没有 id")

        stem = str(q.get("question") or "").strip()
        if not stem:
            errors.append(f"{where}：题干为空")
        else:
            norm = "".join(stem.split())
            if norm in seen_questions:
                errors.append(f"{where}：题干与第 {seen_questions[norm] + 1} 题重复")
            seen_questions.setdefault(norm, i)

        options = q.get("options")
        if not isinstance(options, list) or not (2 <= len(options) <= 8):
            errors.append(f"{where}：options 需要 2–8 个（推荐 4 个）")
            continue
        options = [str(o).strip() for o in options]
        if any(not o for o in options):
            errors.append(f"{where}：存在空选项")
        if len(set(options)) != len(options):
            errors.append(f"{where}：选项有重复")

        answer = q.get("answer")
        if isinstance(answer, str):
            key = answer.strip().upper()
            if key in LETTERS and LETTERS.index(key) < len(options):
                answer = LETTERS.index(key)
            else:
                errors.append(f"{where}：answer 字母「{q.get('answer')}」不合法")
                answer = None
        elif isinstance(answer, bool) or not isinstance(answer, int):
            errors.append(f"{where}：answer 必须是整数索引或字母")
            answer = None
        if answer is not None and not (0 <= answer < len(options)):
            errors.append(f"{where}：answer 索引 {answer} 超出选项范围")

        raw_d = q.get("difficulty", 2)
        if isinstance(raw_d, bool) or not isinstance(raw_d, int) or not 1 <= raw_d <= 4:
            errors.append(f"{where}：difficulty 必须是 1–4 的整数")
            diffs[2] += 1
        else:
            diffs[raw_d] += 1

        src = str(q.get("src") or "").strip()
        srcs[src or "(未标)"] += 1
        for t in q.get("tags") or []:
            tags[str(t)] += 1

        if not str(q.get("explanation") or "").strip():
            warnings.append(f"{where}：没有解析（可选）")
        if len(stem) > 80:
            warnings.append(f"{where}：题干 {len(stem)} 字，偏长（建议 ≤ 70）")
        if answer is not None and len(options[answer]) == max(len(o) for o in options) and len(options) > 2:
            longest = [o for o in options if len(o) == len(options[answer])]
            if len(longest) == 1:
                warnings.append(f"{where}：正确答案是最长的唯一选项，容易猜")

    report = {
        "file": path.name,
        "bank_id": data.get("id"),
        "name": data.get("name"),
        "count": len(questions),
        "difficulty": dict(sorted(diffs.items())),
        "sources": dict(srcs),
        "tags": len(tags),
    }
    return errors, warnings, report



# ---------------------------------------------------------------- 跨库查重
def _norm_text(text) -> str:
    return "".join(
        ch for ch in str(text or "") if "\u4e00" <= ch <= "\u9fff" or ch.isalnum()
    )


def _bigrams(text: str) -> set:
    return {text[i : i + 2] for i in range(len(text) - 1)}


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _answer_text(q) -> str:
    options = q.get("options") or []
    answer = q.get("answer")
    if isinstance(answer, str):
        key = answer.strip().upper()
        if key in LETTERS:
            answer = LETTERS.index(key)
    if isinstance(answer, int) and 0 <= answer < len(options):
        return _norm_text(options[answer])
    return ""


def cross_bank_duplicates(files: list[Path]) -> list[str]:
    """跨题库查重：相同答案 + 题干高相似，或题干几乎相同。

    按“不同考试载体可共占同一 IP、但不能考同一事实”的规则，跨库只拦重复题，
    返回提示文本列表（不阻断校验通过，供人工处理）。
    """
    entries = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        bank_id = str(data.get("id") or path.stem)
        for i, q in enumerate(data.get("questions") or [], 1):
            if not isinstance(q, dict):
                continue
            stem = _norm_text(q.get("question"))
            if not stem:
                continue
            entries.append(
                {
                    "file": path.name,
                    "bank": bank_id,
                    "where": f"第 {i} 题",
                    "qid": str(q.get("id") or ""),
                    "stem": stem,
                    "gram": _bigrams(stem),
                    "ans": _answer_text(q),
                    "question": str(q.get("question") or "").strip(),
                }
            )

    hits = []
    for i in range(len(entries)):
        a = entries[i]
        for j in range(i + 1, len(entries)):
            b = entries[j]
            if a["file"] == b["file"]:
                continue
            sim = _jaccard(a["gram"], b["gram"])
            same_ans = bool(a["ans"]) and a["ans"] == b["ans"]
            if sim >= 0.85:
                hits.append(
                    f"同题嫌疑({sim:.2f})：{a['bank']} {a['where']}（{a['qid']}）"
                    f" ↔ {b['bank']} {b['where']}（{b['qid']}）：{a['question'][:28]}"
                )
            elif same_ans and sim >= 0.45:
                hits.append(
                    f"同答案且题干相似({sim:.2f})：{a['bank']} {a['where']}（{a['qid']}）"
                    f" ↔ {b['bank']} {b['where']}（{b['qid']}）：{a['question'][:28]}"
                )
    return hits


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("用法：python tools/validate_bank.py <题库.json> [更多题库...]")
        return 1

    files: list[Path] = []
    total_err = 0
    for pattern in argv[1:]:
        matched = sorted(Path().glob(pattern)) if any(c in pattern for c in "*?[") else [Path(pattern)]
        for path in matched:
            if path.name.startswith("_") or path.suffix.lower() != ".json":
                continue
            files.append(path)
            errors, warnings, report = validate_file(path)
            print(f"\n=== {path} ===")
            print(f"题库：{report.get('name')}（{report.get('bank_id')}） 题数：{report.get('count')}")
            print(f"难度分布：{report.get('difficulty')}")
            print(f"来源分布：{report.get('sources')}")
            for e in errors:
                print(f"  ❌ {e}")
            for w in warnings[:20]:
                print(f"  ⚠️ {w}")
            if len(warnings) > 20:
                print(f"  … 另有 {len(warnings) - 20} 条警告")
            total_err += len(errors)
            print("结果：" + ("✅ 通过" if not errors else f"❌ {len(errors)} 个错误"))

    if len(files) > 1:
        hits = cross_bank_duplicates(files)
        print("\n=== 跨库查重（相同答案+相似题干 / 题干近乎相同）===")
        if not hits:
            print("✅ 未发现跨库重复题")
        else:
            for h in hits[:30]:
                print(f"  ⚠️ {h}")
            if len(hits) > 30:
                print(f"  … 另有 {len(hits) - 30} 条")

    return 0 if total_err == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
