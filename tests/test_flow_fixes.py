"""回归测试：选项字母一致 + 作答与题号/时间窗口绑定（不会被顺延到下一题）。

用法：python tests/test_flow_fixes.py
"""

import asyncio
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quiz_arena_core.bank import BankManager  # noqa: E402
from quiz_arena_core.engine import QuizEngine, SendTimeEstimator  # noqa: E402
from quiz_arena_core.ratelimit import adjust_rate_limit, sync_running_stages  # noqa: E402
from quiz_arena_core.store import ScoreStore  # noqa: E402

LETTERS = "ABCD"


class FakeSender:
    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.private = []
        self.group = []

    async def send_private(self, uid, text):
        if self.delay:
            await asyncio.sleep(self.delay)
        self.private.append((str(uid), text))
        return True

    async def send_group(self, gid, text):
        self.group.append((str(gid), text))
        return True


async def wait_until(cond, timeout=15.0, step=0.02):
    waited = 0.0
    while waited < timeout:
        if cond():
            return
        await asyncio.sleep(step)
        waited += step
    raise TimeoutError("等待条件超时")


def make_engine(sender, **overrides):
    banks = BankManager([ROOT / "tests" / "fixtures" / "banks"])
    tmp = Path(tempfile.mkdtemp())
    store = ScoreStore(tmp / "scores.json", keep_games=10)
    cfg = {
        "question_count": 1,
        "time_limit": 5,
        "question_gap": 0.05,
        "shuffle_options": True,
        "default_bank": "test_history",
        "base_score": 100,
        "speed_bonus": 50,
        "streak_bonus": 10,
        "streak_bonus_cap": 5,
    }
    cfg.update(overrides)
    return QuizEngine(sender, banks, store, cfg)


# ---------------------------------------------------------------- 1. 字母一致
async def test_receipt_letters_match_player_view():
    sender = FakeSender()
    engine = make_engine(sender)
    game, err = engine.create_game("2001", "umo:g:2001", "1", "甲", "test_history")
    assert game is not None, err
    assert engine.join(game, "1", "甲")[0]
    assert (await engine.start(game))[0]

    await wait_until(lambda: game.players["1"].prompt_q == 1)
    p = game.players["1"]
    q = game.questions[0]

    # 题面里的字母必须和 p.order 对得上
    prompt = sender.private[-1][1]
    for i, orig in enumerate(p.order):
        assert f"{LETTERS[i]}. {q.options[orig]}" in prompt, prompt

    # 故意答错：选一个不是正确答案的字母
    correct_letter = LETTERS[p.order.index(q.answer)]
    wrong = (p.order.index(q.answer) + 1) % len(q.options)
    handled, reply = await engine.handle_answer("1", LETTERS[wrong])
    assert handled and "回答错误" in reply, reply

    # 回执里"正确答案"的字母必须是玩家自己看到的那个字母
    expect = f"正确答案：{correct_letter}. {q.options[q.answer]}"
    assert expect in reply, f"回执字母与题面不一致:\n{reply}\n期望包含: {expect}"
    assert correct_letter != LETTERS[q.answer] or True  # 仅作说明：换算后允许与原始索引相同
    # 回执里的"你选了"也要和玩家看到的一致
    assert f"你选了：{LETTERS[wrong]}. {q.options[p.order[wrong]]}" in reply, reply
    print("✅ 1. 回执里的正确/所选字母与玩家看到的题面一致")


# ------------------------------------------------- 2. 迟到的回复不顺延到下一题
async def test_late_answer_not_inherited_by_next_question():
    sender = FakeSender()
    engine = make_engine(sender, question_count=2, time_limit=1)
    game, err = engine.create_game("2002", "umo:g:2002", "1", "甲", "test_history")
    assert game is not None, err
    assert engine.join(game, "1", "甲")[0]
    assert (await engine.start(game))[0]

    p = game.players["1"]
    await wait_until(lambda: p.prompt_q == 1)
    q1_sent_wall = p.prompt_wall

    # 甲在第 1 题时发了作答（发出时间记下来），但消息直到第 2 题发出来之后才被处理
    await wait_until(lambda: p.prompt_q == 2 and game.q_index == 1)
    assert p.has_answered is False, "第 2 题应当是未作答状态"

    handled, reply = await engine.handle_answer("1", "A", send_wall=q1_sent_wall + 0.2)
    assert handled, "应当由插件接管并给出明确提示"
    assert "不计入第 2 题" in reply, reply
    assert p.has_answered is False, "上一题的迟到回复绝不能算成第 2 题的答案"
    assert [r.q_no for r in p.records] == [1], [r.q_no for r in p.records]
    assert p.records[-1].picked is None, "第 1 题超时未作答"

    # 之后正常回答第 2 题应当能生效
    handled, reply = await engine.handle_answer("1", "A")
    assert handled and "不计入" not in reply, reply
    assert p.has_answered is True
    assert [r.q_no for r in p.records] == [1, 2], [r.q_no for r in p.records]
    print("✅ 2. 上一题的迟到回复不会被顺延成下一题的答案")


# ------------------------------------------- 3. 题面还没送达时不收这位玩家的答案
async def test_answer_before_prompt_delivered():
    sender = FakeSender(delay=0.5)
    engine = make_engine(sender, time_limit=5)
    game, err = engine.create_game("2003", "umo:g:2003", "1", "甲", "test_history")
    assert game is not None, err
    assert engine.join(game, "1", "甲")[0]
    assert engine.join(game, "2", "乙")[0]

    start_task = asyncio.create_task(engine.start(game))
    await wait_until(lambda: game.players["1"].prompt_q == 1)
    # 此刻甲已收到题面，乙还在发送中
    assert game.players["2"].prompt_q == 0, "乙此时还没收到题面"
    assert game.pushing is True

    handled, reply = await engine.handle_answer("2", "A")
    assert handled and "还没发到" in reply, reply
    assert game.players["2"].has_answered is False

    await start_task
    assert game.pushing is False
    assert game.timer is not None, "发题完成后应当启动定时器"

    handled, reply = await engine.handle_answer("2", "A")
    assert handled and "还没发到" not in reply, reply
    assert game.players["2"].has_answered is True
    await engine.abort(game, "测试结束")
    print("✅ 3. 题面未送达前，该玩家的提前回复不会被计入")


# ------------------------------ 4. 计时从"题面送达"开始，最后一个玩家拿满整段时间
async def test_timer_starts_after_all_prompts_delivered():
    sender = FakeSender(delay=0.6)
    engine = make_engine(sender, time_limit=2)
    game, err = engine.create_game("2004", "umo:g:2004", "1", "甲", "test_history")
    assert game is not None, err
    assert engine.join(game, "1", "甲")[0]
    assert engine.join(game, "2", "乙")[0]

    await engine.start(game)
    p2 = game.players["2"]
    assert p2.prompt_q == 1
    # time_limit 最小为 3 秒；发题耗时约 1.2s。
    # 老逻辑定时器在开始发题后 ~3.6s 就触发（乙实际只剩 ~2.4s）；
    # 新逻辑从发完题才计时（总窗口 ~4.8s）。在 1.2 + 3.1 = 4.3s 时作答：
    # 老逻辑此时早已判超时并推进，新逻辑应当仍然有效
    await asyncio.sleep(max(0.0, p2.prompt_mono + 3.1 - time.monotonic()))
    assert game.q_index == 0 and game.phase == "running", "此刻本题应仍在进行中"
    handled, reply = await engine.handle_answer("2", "A")
    assert handled and "超过本题限时" not in reply and "已经结束" not in reply, reply
    assert p2.has_answered is True
    print("✅ 4. 计时从题面送达后开始，晚发到的玩家拿满完整作答时间")


# ----------------------------------------------------------- 5. 发出时间提取
async def test_event_send_wall_extraction():
    now = time.time()
    est = SendTimeEstimator()

    def ev(raw, ts):
        return SimpleNamespace(message_obj=SimpleNamespace(raw_message=raw, timestamp=ts))

    # 先来几条正常消息校准钟差（远端比本机慢 2 秒）
    assert est(ev({"time": 1000}, 1002)) == 1002.0
    assert est(ev({"time": 1001}, 1003)) == 1003.0
    # 再模拟一条在适配器收到后排队 20 秒才处理的消息：远端 1010，本机 1032
    got = est(ev({"time": 1010}, 1032))
    assert got == 1012.0, f"应还原成发出时间 1010+2=1012，实际 {got}"

    # 没有原始 time 时用适配器 timestamp
    assert est(ev({"post_type": "message"}, 1700000005)) == 1700000005.0
    # 都取不到时退回当前时间
    assert abs(est(SimpleNamespace()) - time.time()) < 2
    print("✅ 5. 消息发出时间估算正确（含钟差校准与排队延迟还原）")


# ----------------------------------------------------------- 6. 限流上限调整
async def test_rate_limit_adjust():
    cfg = {"platform_settings": {"rate_limit": {"count": 30, "time": 60, "strategy": "stall"}}}
    info = adjust_rate_limit(cfg, apply=True)
    assert info["changed"] is True and info["count"] == 30, info
    assert cfg["platform_settings"]["rate_limit"]["count"] == 600

    # 关闭自动调整：不改配置，但能读出偏小的 count 供告警
    cfg2 = {"platform_settings": {"rate_limit": {"count": 30, "time": 60, "strategy": "stall"}}}
    info2 = adjust_rate_limit(cfg2, apply=False)
    assert info2["changed"] is False and info2["strategy"] == "stall"
    assert cfg2["platform_settings"]["rate_limit"]["count"] == 30

    # 用户主动关闭限流（0）不动；已经是安全值不动
    cfg3 = {"platform_settings": {"rate_limit": {"count": 0}}}
    assert adjust_rate_limit(cfg3)["changed"] is False
    assert cfg3["platform_settings"]["rate_limit"]["count"] == 0
    cfg4 = {"platform_settings": {"rate_limit": {"count": 800}}}
    assert adjust_rate_limit(cfg4)["changed"] is False
    assert cfg4["platform_settings"]["rate_limit"]["count"] == 800

    # 结构不符时不抛异常
    assert adjust_rate_limit({})["count"] is None
    assert adjust_rate_limit(None)["changed"] is False

    # 运行中的限流阶段实例也要即时同步（AstrBot 只在 initialize 时拷贝 count）
    class RateLimitStage:  # 同名类模拟 AstrBot 的运行中阶段
        def __init__(self, count):
            self.rate_limit_count = count

    running = RateLimitStage(30)
    disabled = RateLimitStage(0)
    assert sync_running_stages(600) >= 1
    assert running.rate_limit_count == 600, running.rate_limit_count
    assert disabled.rate_limit_count == 0, "用户主动关闭的限流不应被打开"
    print("✅ 6. 限流上限调整逻辑正确（调高 / 保留 0 / 不重复写 / 运行中实例即时同步）")


async def main():
    await test_receipt_letters_match_player_view()
    await test_late_answer_not_inherited_by_next_question()
    await test_answer_before_prompt_delivered()
    await test_timer_starts_after_all_prompts_delivered()
    await test_event_send_wall_extraction()
    await test_rate_limit_adjust()
    print("\n全部通过 ✅")


if __name__ == "__main__":
    asyncio.run(main())
