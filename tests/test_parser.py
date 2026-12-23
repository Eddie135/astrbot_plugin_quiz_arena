"""指令解析自测：python tests/test_parser.py"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quiz_arena_core import parser  # noqa: E402

CASES = [
    # (输入, 期望)
    ("/答题", ("bare", "")),
    ("答题", ("bare", "")),
    ("。答题", ("bare", "")),
    ("/答题 开始", ("start", "")),
    ("/答题开始", ("start", "")),
    ("/答题 开始 二次元", ("start", "二次元")),
    ("/答题 报名", ("join", "")),
    ("答题报名", ("join", "")),
    ("/答题 取消报名", ("leave", "")),
    ("/答题 题库", ("bank", "")),
    ("/答题 题库 2", ("bank", "2")),
    ("/答题 题库 测试 二次元", ("bank", "测试 二次元")),
    ("/答题 换题库 历史", ("bank", "历史")),
    ("/答题 发题", ("go", "")),
    ("/答题 开考", ("go", "")),
    ("/答题 状态", ("status", "")),
    ("/答题 结束", ("stop", "")),
    ("/答题 重置", ("reset", "")),
    ("/答题 导入", ("import", "")),
    ("/答题导入", ("import", "")),
    ("/答题 导入题库", ("import", "")),
    ("/答题 同步题库", ("import", "")),
    ("/答题 战绩", ("stats", "")),
    ("/答题 排行", ("rank", "")),
    ("/答题 排行 test_acg", ("rank", "test_acg")),
    ("/答题 帮助", ("help", "")),
    ("/答题 help", ("help", "")),
    # 不应被拦截
    ("答题游戏真好玩", None),
    ("今天答题了吗", None),
    ("报名", None),
    ("", None),
    ("/其它 指令", None),
    ("A", None),
]

failed = 0
for text, expect in CASES:
    got = parser.parse(text)
    ok = got == expect
    if not ok:
        failed += 1
    print(f"{'OK ' if ok else 'FAIL'} {text!r} -> {got}（期望 {expect}）")

print("\n全部通过 ✅" if not failed else f"\n{failed} 条失败 ❌")
sys.exit(1 if failed else 0)
