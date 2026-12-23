"""离线模拟：不开 AstrBot，直接把一整局跑通，验证引擎逻辑。

用法：python tests/simulate.py
"""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quiz_arena_core.bank import BankManager  # noqa: E402
from quiz_arena_core.engine import QuizEngine  # noqa: E402
from quiz_arena_core.store import ScoreStore  # noqa: E402

LETTERS = "ABCD"


class FakeSender:
    def __init__(self):
        self.private = []
        self.group = []

    async def send_private(self, uid, text):
        self.private.append((str(uid), text))
        return True

    async def send_group(self, gid, text):
        self.group.append((str(gid), text))
        return True


async def wait_until(cond, timeout=15.0, step=0.05):
    waited = 0.0
    while waited < timeout:
        if cond():
            return True
        await asyncio.sleep(step)
        waited += step
    raise TimeoutError("等待条件超时")


async def main():
    banks = BankManager([ROOT / "tests" / "fixtures" / "banks"])
    print("题库：", [(b.id, b.name, len(b.questions)) for b in banks.list_banks()])
    print("题库错误：", banks.errors)
    assert len(banks.list_banks()) == 3, "应当加载到 3 个测试题库"
    assert not banks.errors

    tmp = Path(tempfile.mkdtemp())
    store = ScoreStore(tmp / "scores.json", keep_games=10)
    sender = FakeSender()
    cfg = {
        "question_count": 4,
        "time_limit": 2,
        "question_gap": 0,
        "shuffle_options": True,
        "reveal_answer_in_group": True,
        "base_score": 100,
        "speed_bonus": 50,
        "streak_bonus": 10,
        "streak_bonus_cap": 5,
        "default_bank": "",
    }
    engine = QuizEngine(sender, banks, store, cfg)

    # 1. 开局 + 报名
    game, err = engine.create_game("1001", "umo:group:1001", "9", "主持人", "二次元")
    assert game is not None, err
    assert game.bank_id == "test_acg", game.bank_id
    for uid, name in [("1", "甲"), ("2", "乙"), ("3", "丙")]:
        ok, err = engine.join(game, uid, name)
        assert ok, err
    ok, err = engine.join(game, "1", "甲")
    assert not ok, "重复报名应当被拒绝"

    # 2. 任何人换题库（支持编号、id、名称子串）
    ok, bank, err = engine.set_bank(game, "历史")
    assert ok and bank.id == "test_history", err
    print("换题库 ->", bank.name)

    # 3. 开考
    ok, err = await engine.start(game)
    assert ok, err
    print("\n=== 报名公告 ===")
    print(sender.group[0][1])

    # 4. 逐题作答
    for q in range(4):
        await wait_until(
            lambda: all(game.players[u].prompt_q == q + 1 for u in ("1", "2", "3"))
        )
        q_obj = game.questions[q]
        for uid in ["1", "2", "3"]:
            if q == 2 and uid == "3":
                continue  # 丙这一题不答，测超时
            p = game.players[uid]
            if q == 1 and uid == "1":
                choice = (p.order.index(q_obj.answer) + 1) % len(q_obj.options)  # 故意答错
            else:
                choice = p.order.index(q_obj.answer)
            handled, reply = await engine.handle_answer(uid, LETTERS[choice])
            assert handled, "作答应当被接管"
            if uid == "1":
                print(f"\n--- 第 {q + 1} 题 甲的私聊回执 ---\n{reply}")
        if q == 2:
            await asyncio.sleep(2.8)  # 等定时器超时推进

    await wait_until(lambda: game.group_id not in engine.games, timeout=20)
    print("\n=== 群内最后几条 ===")
    for _, text in sender.group[-3:]:
        print(text)
        print("-" * 30)

    # 默认配置下：群里不应出现每题结果播报，结算里也不应有每题正确率
    group_texts = "\n".join(t for _, t in sender.group)
    assert "题结束：" not in group_texts, "默认不应在群内播报每题结果"
    assert "每题正确率" not in group_texts, "结算里不应再有每题正确率"
    assert "已私聊发出" in group_texts, "发题提示默认保留"
    print("默认播报行为校验通过：群内无每题结果、无每题正确率")

    print("\n=== 丙的个人总结（超时那题应为未作答）===")
    summary = [t for uid, t in sender.private if uid == "3"][-1]
    print(summary)

    # 5. 结束后私聊不再被接管
    handled, _ = await engine.handle_answer("1", "A")
    assert not handled, "对局结束后不应拦截私聊"

    # 6. 存档
    data = json.loads((tmp / "scores.json").read_text(encoding="utf-8"))
    print("\n=== 存档 ===")
    print(json.dumps(data["users"], ensure_ascii=False, indent=2))
    print("\n=== 排行 ===")
    print(store.ranking())
    print(store.format_user("1", "甲"))

    # 7. 打开「每题结果播报」后再跑一局，确认这条路径仍然可用
    cfg["report_question_result"] = True
    cfg["question_count"] = 2
    sender.group.clear()
    game2, err = engine.create_game("1002", "umo:group:1002", "9", "主持人", "世界通识")
    assert game2 is not None, err
    for uid, name in [("1", "甲"), ("2", "乙")]:
        ok, err = engine.join(game2, uid, name)
        assert ok, err
    ok, err = await engine.start(game2)
    assert ok, err
    for q in range(2):
        await wait_until(
            lambda: all(game2.players[u].prompt_q == q + 1 for u in ("1", "2"))
        )
        q_obj = game2.questions[q]
        for uid in ["1", "2"]:
            p = game2.players[uid]
            handled, _ = await engine.handle_answer(uid, LETTERS[p.order.index(q_obj.answer)])
            assert handled
    await wait_until(lambda: game2.group_id not in engine.games, timeout=20)
    texts2 = "\n".join(t for _, t in sender.group)
    assert "题结束：" in texts2, "打开开关后应当播报每题结果"
    print("\n开关校验通过：report_question_result=True 时群内会播报每题结果")

    print("\n全部断言通过 ✅")


if __name__ == "__main__":
    asyncio.run(main())
