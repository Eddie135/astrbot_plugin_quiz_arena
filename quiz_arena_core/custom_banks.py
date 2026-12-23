"""自定义题库上传导入（配合 AstrBot 插件配置项 `type: "file"`）。

WebUI 插件配置页里的「上传文件」会把 JSON 存到：

    data/plugin_data/<插件名>/files/custom_bank_files/<文件名>

配置项 `custom_bank_files` 保存的是相对路径列表。本模块在启动、发
`/答题 题库`、`/答题 导入` 时做同步：

1. 读取配置里的路径，限制在 `files/custom_bank_files/` 下，防路径穿越；
2. 限制单文件 2 MB、最多 2000 题，解析并严格校验题库格式；
3. 禁止与内置/额外目录题库重名，也禁止多个上传文件使用同一个 id；
4. 校验通过后原子写入 `plugin_data/<插件名>/custom_banks/<id>.json`；
5. 把已不在配置里的旧导入副本删掉（题库下架）。

这样原始上传文件由 AstrBot 保存，插件只维护一份“生效中的自定义题库”副本，
不会改动插件目录，也不会误碰内置题库。
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

UPLOAD_FOLDER = "custom_bank_files"
CUSTOM_DIR_NAME = "custom_banks"
UPLOAD_REL_PREFIX = ("files", UPLOAD_FOLDER)

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_QUESTIONS = 2000
MIN_OPTIONS = 2
MAX_OPTIONS = 8
MAX_ERRORS_PER_FILE = 20
LETTERS = "ABCDEFGH"

# 题库 id 会直接用作 custom_banks/<id>.json 的文件名，只允许安全字符
BANK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")


@dataclass
class SyncReport:
    configured: int = 0
    imported: List[Tuple[str, str, int]] = field(default_factory=list)  # (id, name, 题数)
    removed: List[str] = field(default_factory=list)  # 被下架的题库 id
    errors: List[str] = field(default_factory=list)
    changed: bool = False


def upload_root(data_dir: Path) -> Path:
    return (Path(data_dir).resolve(strict=False) / "files" / UPLOAD_FOLDER).resolve(strict=False)


def custom_dir(data_dir: Path) -> Path:
    return (Path(data_dir).resolve(strict=False) / CUSTOM_DIR_NAME).resolve(strict=False)


def _relative_parts(rel: object) -> Optional[Tuple[str, ...]]:
    """把配置里的相对路径拆成安全路径段；只接受 files/custom_bank_files/<文件名>。"""
    if not isinstance(rel, str):
        return None
    norm = rel.strip().replace("\\", "/")
    if not norm or norm.startswith("/"):
        return None
    parts = norm.split("/")
    if len(parts) != 3:
        return None
    if tuple(parts[:2]) != UPLOAD_REL_PREFIX:
        return None
    if any(part in ("", ".", "..") for part in parts):
        return None
    return tuple(parts)


def _under(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except ValueError:
        return False


def _atomic_write(target: Path, content: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(content)
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _validate_bank(
    data: object,
    bank_id: str,
    reserved_ids: set,
    seen_ids: set,
) -> Tuple[Optional[dict], List[str]]:
    """校验并规范化一份题库数据；返回 (规范化题库, 错误列表)。"""
    errors: List[str] = []
    overflow = 0

    def add(msg: str) -> None:
        nonlocal overflow
        if len(errors) < MAX_ERRORS_PER_FILE:
            errors.append(msg)
        else:
            overflow += 1

    if not isinstance(data, dict):
        return None, ["顶层必须是 JSON 对象"]

    if not isinstance(data.get("id"), str) or not data["id"].strip():
        add("缺少 id（必须是字符串）")
    elif not BANK_ID_RE.fullmatch(data["id"].strip()):
        add("id 只能包含英文字母、数字、下划线和短横线，长度 1–40，且首字符不能是符号")
    elif data["id"].strip() in reserved_ids:
        add(f"id「{data['id'].strip()}」与已有题库重复，请换一个 id")
    elif data["id"].strip() in seen_ids:
        add(f"id「{data['id'].strip()}」与另一个上传题库重复，请换一个 id")

    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        add("缺少 name（题库显示名）")
        name = ""

    raw_questions = data.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        add("缺少非空 questions 数组")
        raw_questions = []
    elif len(raw_questions) > MAX_QUESTIONS:
        add(f"题量超过上限（{len(raw_questions)} 题 > {MAX_QUESTIONS} 题）")

    normalized_questions: List[dict] = []
    seen_qids: set = set()
    seen_stems: dict = {}

    for i, raw in enumerate(raw_questions, start=1):
        where = f"第 {i} 题"
        if not isinstance(raw, dict):
            add(f"{where}：必须是 JSON 对象")
            continue

        raw_qid = raw.get("id")
        if raw_qid is None or (isinstance(raw_qid, str) and not raw_qid.strip()):
            if bank_id and BANK_ID_RE.fullmatch(bank_id):
                qid = f"{bank_id}_{i:04d}"
            else:
                qid = f"custom_{i:04d}"
        elif isinstance(raw_qid, str):
            qid = raw_qid.strip()
        else:
            add(f"{where}：id 必须是字符串")
            qid = f"q_{i:04d}"
        if qid in seen_qids:
            add(f"{where}：题目 id「{qid}」重复")
        seen_qids.add(qid)

        stem = raw.get("question")
        if not isinstance(stem, str) or not stem.strip():
            add(f"{where}：缺少 question（题干）")
            stem = ""
        else:
            stem = stem.strip()
            norm_stem = "".join(stem.split())
            if norm_stem in seen_stems:
                add(f"{where}：题干与第 {seen_stems[norm_stem]} 题重复")
            else:
                seen_stems[norm_stem] = i

        raw_options = raw.get("options")
        options: List[str] = []
        options_ok = False
        if not isinstance(raw_options, list):
            add(f"{where}：options 必须是数组")
        elif not (MIN_OPTIONS <= len(raw_options) <= MAX_OPTIONS):
            add(f"{where}：options 需要 {MIN_OPTIONS}–{MAX_OPTIONS} 个（推荐 4 个），当前 {len(raw_options)} 个")
        else:
            options_ok = True
            for opt in raw_options:
                options.append(str(opt).strip())
            if any(not opt for opt in options):
                add(f"{where}：options 里存在空选项")
            if len(set(options)) != len(options):
                add(f"{where}：options 里有重复选项")

        raw_answer = raw.get("answer")
        answer_idx: Optional[int] = None
        if not options_ok:
            # options 本身不合法时，不再根据空/不完整选项表重复报 answer 范围问题
            pass
        elif isinstance(raw_answer, bool):
            add(f"{where}：answer 不能是布尔值，请写 0 起索引或字母 A–H")
        elif isinstance(raw_answer, int):
            if 0 <= raw_answer < len(options):
                answer_idx = raw_answer
            else:
                add(f"{where}：answer 索引 {raw_answer} 超出选项范围")
        elif isinstance(raw_answer, str):
            key = raw_answer.strip().upper()
            if len(key) == 1 and key in LETTERS and LETTERS.index(key) < len(options):
                answer_idx = LETTERS.index(key)
            else:
                add(f"{where}：answer 字母「{raw_answer}」不合法（可用 A–H，且不能超过选项数）")
        else:
            add(f"{where}：缺少 answer（请写 0 起索引或字母 A–H）")

        raw_diff = raw.get("difficulty", 2)
        if isinstance(raw_diff, bool) or not isinstance(raw_diff, int) or not 1 <= raw_diff <= 4:
            add(f"{where}：difficulty 必须是 1–4 的整数")
            difficulty = 2
        else:
            difficulty = raw_diff

        raw_exp = raw.get("explanation", "")
        if raw_exp is None:
            explanation = ""
        elif isinstance(raw_exp, str):
            explanation = raw_exp.strip()
        else:
            add(f"{where}：explanation 必须是字符串")
            explanation = ""

        raw_tags = raw.get("tags")
        tags: List[str] = []
        if raw_tags is None:
            pass
        elif not isinstance(raw_tags, list):
            add(f"{where}：tags 必须是字符串数组")
        else:
            for tag in raw_tags:
                if not isinstance(tag, str):
                    add(f"{where}：tags 里只能放字符串")
                    continue
                if tag.strip():
                    tags.append(tag.strip())

        q_item = {
            "id": qid,
            "question": stem,
            "options": options,
            "answer": answer_idx if answer_idx is not None else 0,
            "explanation": explanation,
            "difficulty": difficulty,
            "tags": tags,
        }
        for key in ("src", "source_url"):
            val = raw.get(key)
            if val is None:
                continue
            if not isinstance(val, str):
                add(f"{where}：{key} 必须是字符串")
                continue
            if val.strip():
                q_item[key] = val.strip()
        if "verified" in raw:
            if isinstance(raw["verified"], bool):
                q_item["verified"] = raw["verified"]
            else:
                add(f"{where}：verified 必须是 true 或 false")
        normalized_questions.append(q_item)

    if overflow:
        errors.append(f"另有 {overflow} 处错误未列出")

    if errors:
        return None, errors

    normalized = {
        "id": bank_id,
        "name": name.strip(),
        "description": str(data.get("description") or "").strip(),
        "source": str(data.get("source") or "").strip(),
        "version": 1,
        "questions": normalized_questions,
    }
    if isinstance(data.get("version"), int) and not isinstance(data.get("version"), bool) and data["version"] > 0:
        normalized["version"] = data["version"]
    return normalized, []


def _read_uploaded_file(path: Path) -> Tuple[Optional[object], Optional[str]]:
    try:
        st = path.stat()
    except OSError as e:
        return None, f"读取文件失败：{e}"
    if not path.is_file():
        return None, "不是普通文件"
    if st.st_size <= 0:
        return None, "文件为空"
    if st.st_size > MAX_FILE_BYTES:
        return None, f"文件过大（{st.st_size} 字节 > {MAX_FILE_BYTES} 字节，约 2 MB）"
    try:
        raw = path.read_bytes()
    except OSError as e:
        return None, f"读取文件失败：{e}"
    if len(raw) > MAX_FILE_BYTES:
        return None, f"文件过大（超过 {MAX_FILE_BYTES} 字节，约 2 MB）"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, "文件不是 UTF-8 编码"
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, f"JSON 解析失败（第 {e.lineno} 行第 {e.colno} 列）：{e.msg}"


def sync_custom_banks(
    data_dir: Path,
    config_files: object,
    reserved_ids: Iterable[str] = (),
) -> SyncReport:
    """同步配置里的自定义题库上传文件到 `custom_banks/`。

    `reserved_ids` 是内置题库 + 额外目录题库的 id，自定义题库不能与之冲突。
    """
    report = SyncReport()
    data_dir = Path(data_dir).resolve(strict=False)
    custom_root = custom_dir(data_dir)
    uploads_root = upload_root(data_dir)
    reserved = {str(x) for x in reserved_ids}

    try:
        custom_root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        report.errors.append(f"无法创建自定义题库目录：{e}")
        return report

    if config_files is None:
        raw_list: list = []
    elif isinstance(config_files, (list, tuple)):
        raw_list = list(config_files)
    else:
        report.errors.append("custom_bank_files 配置格式异常：应为上传文件路径列表")
        raw_list = []
    report.configured = len(raw_list)

    seen_ids: set = set()
    desired_ids: set = set()
    seen_paths: set = set()

    for rel in raw_list:
        parts = _relative_parts(rel)
        if parts is None:
            label = str(rel)[:60] if rel is not None else "(空)"
            report.errors.append(f"{label}：上传路径无效（应位于 files/custom_bank_files/ 下）")
            continue
        rel_key = "/".join(parts)
        if rel_key in seen_paths:
            continue
        seen_paths.add(rel_key)
        label = parts[-1]
        source = data_dir.joinpath(*parts)
        if not _under(source, uploads_root):
            report.errors.append(f"{label}：路径超出上传目录")
            continue
        if not source.exists():
            report.errors.append(f"{label}：上传文件不存在（可能已被删除）")
            continue
        if source.suffix.lower() != ".json":
            report.errors.append(f"{label}：只支持 .json 文件")
            continue
        if not source.is_file():
            report.errors.append(f"{label}：不是普通文件")
            continue

        data, parse_err = _read_uploaded_file(source)
        if parse_err:
            report.errors.append(f"{label}：{parse_err}")
            continue

        # 先拿一个可能合法的 id 用于错误提示；真正是否合法由校验函数判断
        bank_id = ""
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            bank_id = data["id"].strip()
        normalized, errs = _validate_bank(data, bank_id, reserved, seen_ids)
        if errs:
            report.errors.extend(f"{label}：{msg}" for msg in errs)
            continue
        assert normalized is not None
        clean_id = normalized["id"]
        name = normalized["name"]
        count = len(normalized["questions"])
        target = custom_root / f"{clean_id}.json"
        if target.exists() and not target.is_file():
            report.errors.append(f"{label}：无法写入导入副本（目标不是普通文件）")
            continue
        content = (json.dumps(normalized, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        try:
            old = target.read_bytes() if target.exists() else None
            if old != content:
                _atomic_write(target, content)
                report.changed = True
        except OSError as e:
            report.errors.append(f"{label}：写入导入副本失败：{e}")
            continue
        report.imported.append((clean_id, name, count))
        seen_ids.add(clean_id)
        desired_ids.add(clean_id)

    # 清理已不在本次配置列表里的旧副本（包括校验失败/被删除的文件对应题库）
    try:
        existing = sorted(custom_root.glob("*.json"))
    except OSError:
        existing = []
    for old_file in existing:
        if old_file.stem in desired_ids:
            continue
        try:
            if old_file.is_file():
                old_file.unlink()
                report.removed.append(old_file.stem)
                report.changed = True
        except OSError as e:
            report.errors.append(f"{old_file.name}：清理旧副本失败：{e}")

    return report
