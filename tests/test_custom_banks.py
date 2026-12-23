"""自定义上传题库自测：python tests/test_custom_banks.py

不依赖 AstrBot：直接在临时目录里模拟
`data/plugin_data/<插件名>/files/custom_bank_files/` 的上传文件与配置路径列表。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quiz_arena_core.bank import BankManager  # noqa: E402
from quiz_arena_core.custom_banks import (  # noqa: E402
    MAX_FILE_BYTES,
    MAX_QUESTIONS,
    custom_dir,
    sync_custom_banks,
)

RESERVED = {"anime", "acg", "games", "ff14", "cn_history", "world_common"}


def make_dirs():
    root = Path(tempfile.mkdtemp(prefix="quiz_custom_"))
    data = root / "plugin_data" / "astrbot_plugin_quiz_arena"
    uploads = data / "files" / "custom_bank_files"
    uploads.mkdir(parents=True, exist_ok=True)
    return data, uploads


def base_bank(bank_id: str = "my_bank", name: str = "我的题库") -> dict:
    return {
        "id": bank_id,
        "name": name,
        "description": "自编测试题库",
        "source": "self",
        "version": 3,
        "questions": [
            {
                "id": "q001",
                "question": "测试题一：1+1 等于几？",
                "options": ["1", "2", "3", "4"],
                "answer": "B",
                "explanation": "1+1=2。",
                "difficulty": 1,
                "tags": ["数学", "  "],
                "src": "self",
            },
            {
                "question": "测试题二：水的化学式是？",
                "options": ["H2O", "CO2"],
                "answer": 0,
                "tags": ["化学"],
            },
        ],
    }


def put(uploads: Path, name: str, content) -> str:
    path = uploads / name
    if isinstance(content, (bytes, bytearray)):
        path.write_bytes(content)
    elif isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return f"files/custom_bank_files/{name}"


def rel(name: str) -> str:
    return f"files/custom_bank_files/{name}"


def blobs(report) -> str:
    return "\n".join(report.errors)


# ---------------------------------------------------------------- 1. 正常导入
def test_import_normalize_and_reload():
    data, uploads = make_dirs()
    r1 = put(uploads, "my.json", base_bank())
    report = sync_custom_banks(data, [r1], RESERVED)
    assert report.configured == 1
    assert report.imported == [("my_bank", "我的题库", 2)], report.imported
    assert report.errors == [], report.errors
    assert report.changed is True

    target = custom_dir(data) / "my_bank.json"
    assert target.exists()
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["id"] == "my_bank" and saved["version"] == 3
    assert saved["description"] == "自编测试题库" and saved["source"] == "self"
    q1, q2 = saved["questions"]
    assert q1["id"] == "q001" and q1["answer"] == 1 and q1["difficulty"] == 1
    assert q1["tags"] == ["数学"] and q1["src"] == "self"  # 空标签被清理
    assert q2["id"] == "my_bank_0002"  # 缺省 id 自动生成
    assert q2["answer"] == 0 and q2["difficulty"] == 2  # 缺省难度 2
    assert q2["explanation"] == "" and q2["tags"] == ["化学"]

    bm = BankManager([custom_dir(data)])
    assert bm.errors == [], bm.errors
    loaded = bm.get("my_bank")
    assert loaded is not None and loaded.name == "我的题库" and len(loaded.questions) == 2
    assert loaded.questions[0].answer == 1 and loaded.questions[1].answer == 0

    # 再次同步且文件没变：仍报告已导入，但 changed=False，不重复写
    report2 = sync_custom_banks(data, [r1], RESERVED)
    assert report2.imported == [("my_bank", "我的题库", 2)]
    assert report2.changed is False and report2.errors == []

    # 同名覆盖更新：题库内容变化，changed=True，答案/名称更新
    updated = base_bank(name="我的题库 v2")
    updated["questions"] = updated["questions"][:1]
    put(uploads, "my.json", updated)
    report3 = sync_custom_banks(data, [r1], RESERVED)
    assert report3.changed is True
    assert report3.imported == [("my_bank", "我的题库 v2", 1)]
    saved2 = json.loads(target.read_text(encoding="utf-8"))
    assert saved2["name"] == "我的题库 v2" and len(saved2["questions"]) == 1
    print("✅ 1. 正常导入、字段规范化、缺省 id/难度、重载、同名覆盖更新")


# ---------------------------------------------------------------- 2. 格式/字段错误
def test_invalid_contents_rejected():
    data, uploads = make_dirs()
    bad_syntax = put(uploads, "syntax.json", '{"id": "x", "questions": [}')
    not_object = put(uploads, "array.json", "[1, 2, 3]")
    empty = put(uploads, "empty.json", "")
    non_utf8 = put(uploads, "gbk.json", b"\xff\xfe\x00\x00")
    broken = {
        "id": "bad id",
        "name": "   ",
        "questions": [
            {
                "id": "dup",
                "question": "   ",
                "options": ["A", "A"],
                "answer": 5,
                "difficulty": 7,
                "explanation": 123,
                "tags": "数学",
            },
            {
                "id": "dup",
                "question": "第二题",
                "options": ["A", "B", "C"],
                "answer": "Z",
                "difficulty": True,
                "tags": [1],
            },
            {
                "id": "q3",
                "question": "第二题",
                "options": [f"选项{i}" for i in range(9)],
                "answer": 0,
            },
        ],
    }
    bad_fields = put(uploads, "fields.json", broken)

    report = sync_custom_banks(
        data,
        [bad_syntax, not_object, empty, non_utf8, bad_fields],
        RESERVED,
    )
    assert report.imported == [], report.imported
    assert report.changed is False
    text = blobs(report)
    for want in (
        "JSON 解析失败",
        "顶层必须是 JSON 对象",
        "文件为空",
        "不是 UTF-8 编码",
        "fields.json：id 只能包含",
        "fields.json：缺少 name",
        "fields.json：第 1 题：缺少 question",
        "fields.json：第 1 题：options 里有重复选项",
        "fields.json：第 1 题：answer 索引 5 超出选项范围",
        "fields.json：第 1 题：difficulty 必须是 1–4 的整数",
        "fields.json：第 1 题：explanation 必须是字符串",
        "fields.json：第 1 题：tags 必须是字符串数组",
        "fields.json：第 2 题：题目 id「dup」重复",
        "fields.json：第 2 题：answer 字母「Z」不合法",
        "fields.json：第 2 题：difficulty 必须是 1–4 的整数",
        "fields.json：第 2 题：tags 里只能放字符串",
        "fields.json：第 3 题：options 需要 2–8 个",
        "fields.json：第 3 题：题干与第 2 题重复",
    ):
        assert want in text, f"缺少提示 {want!r}\n{text}"
    assert list(custom_dir(data).glob("*.json")) == []

    # 选项数量边界：2 个可以通过，8 个可以通过，9 个不行（上面已测）
    ok_two = base_bank("two_opt")
    ok_two["questions"] = [dict(ok_two["questions"][1])]
    ok_eight = base_bank("eight_opt")
    ok_eight["questions"] = [{
        "id": "q1", "question": "八个选项", "answer": "H",
        "options": [f"选项{i}" for i in range(8)],
        "difficulty": 4, "explanation": "选 H",
    }]
    r2 = put(uploads, "two.json", ok_two)
    r3 = put(uploads, "eight.json", ok_eight)
    rep2 = sync_custom_banks(data, [r2, r3], RESERVED)
    assert rep2.errors == [], rep2.errors
    assert [x[0] for x in rep2.imported] == ["two_opt", "eight_opt"]
    saved8 = json.loads((custom_dir(data) / "eight_opt.json").read_text(encoding="utf-8"))
    assert saved8["questions"][0]["answer"] == 7
    print("✅ 2. JSON/编码/字段/重复/选项数量边界校验与错误提示")


# ---------------------------------------------------------------- 3. id 冲突
def test_id_conflicts():
    data, uploads = make_dirs()
    reserved_file = put(uploads, "builtin.json", base_bank("anime", "冒充动漫"))
    dup1 = put(uploads, "dup1.json", base_bank("dup_bank", "第一个"))
    dup2 = put(uploads, "dup2.json", base_bank("dup_bank", "第二个"))
    report = sync_custom_banks(data, [reserved_file, dup1, dup2], RESERVED)
    assert [x[0] for x in report.imported] == ["dup_bank"]
    assert report.imported[0][1] == "第一个"
    text = blobs(report)
    assert "builtin.json：id「anime」与已有题库重复" in text, text
    assert "dup2.json：id「dup_bank」与另一个上传题库重复" in text, text
    # 第一个合法，第二个冲突跳过
    target = custom_dir(data) / "dup_bank.json"
    assert target.exists()
    assert json.loads(target.read_text(encoding="utf-8"))["name"] == "第一个"
    print("✅ 3. 内置题库 id 保护、多个上传同 id 时只导入第一个并明确报错")


# ---------------------------------------------------------------- 4. 路径与文件安全
def test_path_safety_and_missing_files():
    data, uploads = make_dirs()
    outside = data / "secret.json"
    outside.write_text(json.dumps(base_bank("secret", "越权题库"), ensure_ascii=False), encoding="utf-8")
    txt = put(uploads, "notes.txt", "hello")
    missing = rel("missing.json")
    weird = [
        "files/custom_bank_files/../secret.json",
        "files/custom_bank_files/../../secret.json",
        "files/custom_bank_files/sub/ok.json",
        "files/other_banks/a.json",
        "/files/custom_bank_files/a.json",
        "C:/tmp/a.json",
        "files\\custom_bank_files\\win.json",
        "",
        123,
        None,
        txt,  # 扩展名不是 .json
        missing,
    ]
    report = sync_custom_banks(data, weird, RESERVED)
    assert report.imported == [], report.imported
    assert report.changed is False
    text = blobs(report)
    assert "上传路径无效" in text, text
    assert "notes.txt：只支持 .json 文件" in text, text
    assert "missing.json：上传文件不存在" in text, text
    assert list(custom_dir(data).glob("*.json")) == []
    assert not (data / "custom_banks" / "secret.json").exists()

    # 整数等非法列表项：仍不崩
    rep2 = sync_custom_banks(data, "not-a-list", RESERVED)
    assert rep2.imported == []
    assert "custom_bank_files 配置格式异常" in blobs(rep2)
    print("✅ 4. 路径穿越/目录越界/非 json/缺文件/非法配置类型都被拦截")


# ---------------------------------------------------------------- 5. 下架与清理
def test_removal_cleanup_and_bad_update():
    data, uploads = make_dirs()
    ra = put(uploads, "a.json", base_bank("bank_a", "题库 A"))
    rb = put(uploads, "b.json", base_bank("bank_b", "题库 B"))
    r = sync_custom_banks(data, [ra, rb], RESERVED)
    assert [x[0] for x in r.imported] == ["bank_a", "bank_b"]
    assert len(list(custom_dir(data).glob("*.json"))) == 2

    # 额外放一个历史遗留副本，同步时应被清掉
    stale = custom_dir(data) / "stale.json"
    stale.write_text("{}", encoding="utf-8")

    # 配置里只剩 A：B 与遗留副本都下架
    r2 = sync_custom_banks(data, [ra], RESERVED)
    assert [x[0] for x in r2.imported] == ["bank_a"]
    assert set(r2.removed) == {"bank_b", "stale"}, r2.removed
    assert r2.changed is True and r2.errors == []
    bm = BankManager([custom_dir(data)])
    assert [b.id for b in bm.list_banks()] == ["bank_a"]

    # 配置清空：全部下架，BankManager 不再加载
    r3 = sync_custom_banks(data, [], RESERVED)
    assert r3.imported == [] and r3.removed == ["bank_a"]
    assert [b.id for b in BankManager([custom_dir(data)]).list_banks()] == []

    # 覆盖更新成坏 JSON：旧副本下架并报错，不会留旧题继续跑
    r4a = sync_custom_banks(data, [ra], RESERVED)
    assert r4a.imported and r4a.errors == []
    put(uploads, "a.json", "{ broken")
    r4b = sync_custom_banks(data, [ra], RESERVED)
    assert r4b.imported == [] and r4b.removed == ["bank_a"]
    assert "JSON 解析失败" in blobs(r4b)
    assert not (custom_dir(data) / "bank_a.json").exists()
    print("✅ 5. 从配置移除/清空/更新损坏时自动下架并清理导入副本")


# ---------------------------------------------------------------- 6. 体积与题量上限
def test_size_and_question_limits():
    data, uploads = make_dirs()
    big = put(uploads, "big.json", b"x" * (MAX_FILE_BYTES + 1))
    report = sync_custom_banks(data, [big], RESERVED)
    assert report.imported == []
    assert "文件过大" in blobs(report), blobs(report)

    too_many = {
        "id": "many_bank",
        "name": "太多题",
        "questions": [
            {"id": f"q{i}", "question": f"题 {i}", "options": ["A", "B"], "answer": 0}
            for i in range(MAX_QUESTIONS + 1)
        ],
    }
    many = put(uploads, "many.json", too_many)
    # 先确认这文件没超过 2MB，保证进入题量判断
    assert (uploads / "many.json").stat().st_size <= MAX_FILE_BYTES
    report2 = sync_custom_banks(data, [many], RESERVED)
    assert report2.imported == []
    assert "题量超过上限" in blobs(report2), blobs(report2)
    assert list(custom_dir(data).glob("*.json")) == []
    print("✅ 6. 单文件 2 MB 与 2000 题上限生效")


# ---------------------------------------------------------------- 7. 配置与模板契约
def test_schema_metadata_and_shipped_template():
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    field = schema.get("custom_bank_files")
    assert isinstance(field, dict), "缺少 custom_bank_files 配置项"
    assert field.get("type") == "file" and field.get("default") == []
    assert field.get("file_types") == ["json"]
    assert "4.13" in (ROOT / "metadata.yaml").read_text(encoding="utf-8"), "metadata 需要标注 >=4.13"

    data, uploads = make_dirs()
    template = ROOT / "data" / "banks" / "_template.json"
    rel_path = put(uploads, "template.json", template.read_text(encoding="utf-8"))
    report = sync_custom_banks(data, [rel_path], RESERVED)
    assert report.errors == [], report.errors
    assert report.imported == [("my_bank", "我的题库", 2)], report.imported
    bm = BankManager([custom_dir(data)])
    assert [b.id for b in bm.list_banks()] == ["my_bank"]
    print("✅ 7. 配置 schema、metadata 版本与随插件模板可用")


def main():
    test_import_normalize_and_reload()
    test_invalid_contents_rejected()
    test_id_conflicts()
    test_path_safety_and_missing_files()
    test_removal_cleanup_and_bad_update()
    test_size_and_question_limits()
    test_schema_metadata_and_shipped_template()
    print("\n全部通过 ✅")


if __name__ == "__main__":
    main()
