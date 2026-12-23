"""出题记忆（优先没出过的题）回归测试。

用法：python tests/test_memory.py
"""

import asyncio
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quiz_arena_core.bank import BankManager  # noqa: E402
from quiz_arena_core.engine import QuizEngine  # noqa: E402
from quiz_arena_core.memory import QuestionMemory  # noqa: E402
from quiz_arena_core.models import Question  # noqa: E402
from quiz_arena_core.store import ScoreStore  # noqa: E402


class FakeBank:
    def __init__(self, n=60, bank_id="t"):
        self.id = bank_id
        self.name = "测试"
        self.questions = [
            Question(qid=f"q{i:03d}", question=f"题{i}", options=["A", "B", "C", "D"], answer=0)
            for i in range(n)
        ]


def test_weights():
    tmp = Path(tempfile.mkdtemp())
    mem = QuestionMemory(tmp / "m.json")
    bank_id = "b"
    assert abs(mem.weight(bank_id, "q1") - 1.0) < 1e-9, "没出过的题权重应为 1"
    mem.record(bank_id, ["q1"])
    assert abs(mem.weight(bank_id, "q1") - 0.05) < 1e-9, "刚出过且只出现 1 次：0.5 * 0.1(近期) = 0.05"
    mem.record(bank_id, ["q2"])  # 让 q1 不再属于 recent
    assert abs(mem.weight(bank_id, "q1") - 0.5) < 1e-9, "出过 1 次、非近期：0.5"
    mem.record(bank_id, ["q1"])
    assert abs(mem.weight(bank_id, "q1") - (1 / 3) * 0.1) < 1e-9, "出过 2 次、近期：(1/3) * 0.1"
    mem.record(bank_id, ["q2"])
    assert abs(mem.weight(bank_id, "q1") - 1 / 3) < 1e-9, "出过 2 次：1/3"
    # 没出过的永远比出过的高（即使出过的不在近期）
    assert mem.weight(bank_id, "q9") > mem.weight(bank_id, "q1") > mem.weight(bank_id, "q2")
    print("✅ 1. 权重：没出过 1.0 > 出过 1 次 0.5 > 出过 2 次 0.33，近期出过再乘 0.1")


def test_draw_prefers_unseen_and_balances():
    tmp = Path(tempfile.mkdtemp())
    mem = QuestionMemory(tmp / "m.json")
    rng = random.Random(20261222)
    bank = FakeBank(60)

    # 6 轮 × 10 题：未出过的题严格优先，正好把 60 道题全过一遍
    for _ in range(6):
        got = mem.draw(bank, 10, rng=rng)
        assert len(got) == 10 and len({q.qid for q in got}) == 10, "一轮内不应重复"
        mem.record(bank.id, [q.qid for q in got])
    costs = [mem.seen_count(bank.id, q.qid) for q in bank.questions]
    assert min(costs) == 1 and max(costs) == 1, f"前 6 轮应恰好每题出过 1 次，实际 {sorted(costs)[:5]}...{sorted(costs)[-5:]}"

    # 再来 6 轮，总次数应该还是均匀的（各题 2 次左右）
    for _ in range(6):
        got = mem.draw(bank, 10, rng=rng)
        mem.record(bank.id, [q.qid for q in got])
    costs = [mem.seen_count(bank.id, q.qid) for q in bank.questions]
    assert min(costs) >= 1 and max(costs) <= 3, f"12 轮后次数不应拉开太大差距：{sorted(costs)}"
    assert sum(costs) == 120

    # 近期降权：刚出过的那批题在下一轮里不会被优先抽到
    mem2 = QuestionMemory(tmp / "m2.json")
    b2 = FakeBank(20, "t2")
    first = mem2.draw(b2, 10, rng=rng)
    mem2.record(b2.id, [q.qid for q in first])
    recent = {q.qid for q in first}
    second = {q.qid for q in mem2.draw(b2, 10, rng=rng)}
    assert not (recent & second), f"上一局刚出过的题不应紧接着再出：{recent & second}"
    print("✅ 2. 未出过的题优先，长期次数自动趋于平均，刚出过的不会连着再出")


def test_persistence():
    tmp = Path(tempfile.mkdtemp())
    path = tmp / "m.json"
    mem = QuestionMemory(path)
    mem.record("anime", ["anime_0001", "anime_0002", "anime_0001"])
    mem2 = QuestionMemory(path)
    assert mem2.seen_count("anime", "anime_0001") == 2
    assert mem2.seen_count("anime", "anime_0002") == 1
    assert mem2.seen_count("anime", "anime_0003") == 0
    assert mem2.covered("anime", ["anime_0001", "anime_0002", "anime_0003"]) == 2
    assert mem2.covered("anime") == 2

    # 坏文件不炸，自动当空记忆
    bad = tmp / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    mem3 = QuestionMemory(bad)
    assert mem3.seen_count("x", "y") == 0
    print("✅ 3. 记忆可持久化、跨实例恢复，坏文件能兜底")


async def test_engine_integration():
    banks = BankManager([ROOT / "tests" / "fixtures" / "banks"])
    tmp = Path(tempfile.mkdtemp())
    store = ScoreStore(tmp / "scores.json")
    mem = QuestionMemory(tmp / "question_stats.json")

    class S:
        async def send_private(self, uid, text):
            return True

        async def send_group(self, gid, text):
            return True

    cfg = {"question_count": 4, "time_limit": 30, "prefer_unseen": True, "default_bank": "test_history"}
    engine = QuizEngine(S(), banks, store, cfg, memory=mem)

    used = []
    for i in range(2):
        game, err = engine.create_game(f"300{i}", f"umo:g:300{i}", "1", "甲", "test_history")
        assert game is not None, err
        assert engine.join(game, "1", "甲")[0]
        ok, err = await engine.start(game)
        assert ok, err
        used.append([q.qid for q in game.questions])
        await engine.abort(game, "结束")
    assert not (set(used[0]) & set(used[1])), f"两局之间不该出现重复题：{used}"
    assert mem.covered("test_history") == 8
    assert (tmp / "question_stats.json").exists()

    # 题库列表：每库一行、只保留名称/题量，不拼接长描述；有记录时显示已出数量
    text = engine.bank_list_text()
    assert "已出 8" in text, text
    assert "可用题库（3 个 · 共 36 题）" in text, text
    assert "3. 测试·历史｜12 题（已出 8）" in text, text
    assert "流程测试用题库" not in text, "列表不应再拼接长描述"
    assert "指定题库：/答题 题库 编号或名称" in text, text
    assert "例如：/答题 题库 1" in text, text

    # 关掉开关 → 不读记忆，纯随机，也不再记账
    engine2 = QuizEngine(S(), banks, store, {**cfg, "prefer_unseen": False}, memory=mem)
    game, err = engine2.create_game("3010", "umo:g:3010", "1", "甲", "test_history")
    assert game is not None, err
    assert engine2.join(game, "1", "甲")[0]
    assert (await engine2.start(game))[0]
    assert mem.covered("test_history") == 8, "关闭后不应再记账"
    print("✅ 4. 引擎接入：开局优先抽没出过的题、两局不重题、题库列表显示已出数量、开关可关")


async def main():
    test_weights()
    test_draw_prefers_unseen_and_balances()
    test_persistence()
    await test_engine_integration()
    print("\n全部通过 ✅")


if __name__ == "__main__":
    asyncio.run(main())
