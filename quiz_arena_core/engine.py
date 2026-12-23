"""对局引擎：报名 → 选库 → 私聊发题 → 私聊收答案 → 推进 → 结算。

设计要点
- 所有参赛者**同一道题**，但每人的选项顺序可以各自打乱（防串通）。
- **答完即推进**：所有可达玩家都作答后立刻进入下一题；否则到限时由定时器推进。
- 状态变更全部在同一把 asyncio.Lock 下进行，避免"最后一人作答"和"超时"同时触发两次推进。
- 对局按 group_id 隔离，同一个用户同时只能参加一场。

引擎本身不依赖 AstrBot，只通过 sender / banks / store 三个对象工作，方便离线测试。
"""

from __future__ import annotations

import asyncio
import random
import time
from datetime import datetime
from typing import Optional, Tuple

from .models import (
    PHASE_BETWEEN,
    PHASE_FINISHED,
    PHASE_RUNNING,
    PHASE_SIGNUP,
    AnswerRecord,
    Game,
    Player,
)

LETTERS = "ABCDEFGH"


class SendTimeEstimator:
    """估算私聊消息"用户实际发出"的墙钟时间，用来判断一条回复当时看到的是哪一题。

    数据来源：
    - OneBot 原始事件里的 time（协议端记录的发出时间，可能和本机有时钟差）
    - 适配器收到事件时打的 timestamp（本机时钟）
    两者相减 = 钟差 + 传输/排队延迟（延迟 >= 0），取近期的最小值近似钟差，
    这样既不要求两台机器时钟完全一致，也能把"收到后排队很久才处理"的延迟识别出来。
    取不到原始 time 时退回本机接收时间；两者都没有就退回当前时间。
    """

    def __init__(self, window: int = 40):
        from collections import deque

        self._obs = deque(maxlen=window)
        self._skew = None

    def __call__(self, event) -> float:
        try:
            obj = getattr(event, "message_obj", None)
            raw = getattr(obj, "raw_message", None)
            remote = None
            if raw is not None:
                try:
                    v = raw.get("time") if hasattr(raw, "get") else getattr(raw, "time", None)
                except Exception:
                    v = None
                if isinstance(v, (int, float)) and v > 0:
                    remote = float(v)
            local = getattr(obj, "timestamp", None)
            if not isinstance(local, (int, float)) or local <= 0:
                local = time.time()
            local = float(local)
            if remote is None:
                return local
            obs = local - remote
            # 明显不合理（对端时钟差了几分钟以上）的值不参与校准
            if -300 <= obs <= 300:
                self._obs.append(obs)
                self._skew = min(self._obs)
            skew = self._skew if self._skew is not None else 0.0
            return min(remote + skew, local)
        except Exception:
            return time.time()


class QuizEngine:
    def __init__(self, sender, banks, store, config, memory=None):
        self.sender = sender
        self.banks = banks
        self.store = store
        self.cfg = config
        self.memory = memory  # 出题记忆（QuestionMemory），None 时退化为纯随机
        self.games: dict = {}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ 工具
    def cfg_get(self, key: str, default):
        try:
            value = self.cfg.get(key, default)
        except Exception:
            return default
        return default if value is None else value

    def get_game(self, group_id: str) -> Optional[Game]:
        return self.games.get(str(group_id))

    def _alive(self, game: Game) -> bool:
        """对局是否仍然有效（未被中止 / 被新对局顶替）。"""
        return self.games.get(game.group_id) is game

    def game_of_user(self, uid: str) -> Optional[Game]:
        for game in self.games.values():
            if str(uid) in game.players:
                return game
        return None

    @staticmethod
    def _participants(game: Game):
        return [p for p in game.players.values() if p.reachable]

    def participant_count(self, game: Game) -> int:
        return len(self._participants(game))

    # ------------------------------------------------------------------ 开局
    def create_game(
        self, group_id, group_umo, host_id, host_name, bank_key: str = ""
    ) -> Tuple[Optional[Game], Optional[str]]:
        group_id = str(group_id)
        if group_id in self.games:
            return None, "本群已经有一场对局了，发 /答题 状态 看看进度。"

        bank = self.banks.resolve(bank_key)
        if bank is None:
            bank = self.banks.resolve(self.cfg_get("default_bank", ""))
        if bank is None:
            bank = self.banks.first()
        if bank is None:
            return None, "没有找到可用题库，请先在 data/banks/ 里放题库 JSON。"

        game = Game(
            group_id=group_id,
            group_umo=group_umo,
            host_id=str(host_id),
            host_name=host_name,
            bank_id=bank.id,
            bank_name=bank.name,
            total=max(1, int(self.cfg_get("question_count", 10))),
            time_limit=max(3, int(self.cfg_get("time_limit", 30))),
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        self.games[group_id] = game
        return game, None

    def join(self, game: Game, uid: str, name: str) -> Tuple[bool, Optional[str]]:
        uid = str(uid)
        if game.phase != PHASE_SIGNUP:
            return False, "对局已经开考，不能再报名了。"
        if uid in game.players:
            return False, "你已经报过名了。"
        other = self.game_of_user(uid)
        if other is not None and other.group_id != game.group_id:
            return False, "你正在另一个群的对局中，先打完那一场吧。"
        game.players[uid] = Player(user_id=uid, name=name)
        return True, None

    def leave(self, game: Game, uid: str) -> Tuple[bool, Optional[str]]:
        uid = str(uid)
        if uid not in game.players:
            return False, "你没有报名本局。"
        if game.phase != PHASE_SIGNUP:
            return False, "对局已经开考，不能中途退出。"
        del game.players[uid]
        return True, None

    def set_bank(self, game: Game, key: str) -> Tuple[bool, Optional[object], Optional[str]]:
        if game.phase != PHASE_SIGNUP:
            return False, None, "已经开考，不能再换题库。"
        bank = self.banks.resolve(key)
        if bank is None:
            return False, None, "没找到这个题库，发 /答题 题库 看看有哪些。"
        game.bank_id = bank.id
        game.bank_name = bank.name
        return True, bank, None

    # ------------------------------------------------------------------ 开考
    async def start(self, game: Game) -> Tuple[bool, Optional[str]]:
        if game.phase != PHASE_SIGNUP:
            return False, "对局已经开始了。"
        if not self._participants(game):
            return False, "还没有人报名，发 /答题 报名 参加。"

        prefer_unseen = bool(self.cfg_get("prefer_unseen", True)) and self.memory is not None
        bank = self.banks.get(game.bank_id)
        if prefer_unseen and bank is not None:
            # 优先抽没出过的题；出得多的题权重自动降低（见 memory.py）
            questions = self.memory.draw(bank, game.total)
        else:
            questions = self.banks.draw(game.bank_id, game.total)
        if not questions:
            return False, "这个题库是空的，换一个题库吧。"
        game.questions = questions
        game.q_index = -1
        game.phase = PHASE_RUNNING
        if prefer_unseen:
            try:
                self.memory.record(game.bank_id, [q.qid for q in questions])
            except Exception as e:
                self._log_error("保存出题记忆失败", e)

        await self.sender.send_group(
            game.group_id,
            f"🔔 开考！题库「{game.bank_name}」，共 {game.total} 题，"
            f"每题 {game.time_limit} 秒，全员答完立刻推进。\n题目会私聊发给你，请留意私聊。",
        )
        await self._push_question(game)
        return True, None

    # ------------------------------------------------------------------ 发题
    async def _push_question(self, game: Game) -> None:
        async with self._lock:
            if game.phase == PHASE_FINISHED or not self._alive(game):
                return
            game.q_index += 1
            game.phase = PHASE_RUNNING
            game.pushing = True
            q = game.questions[game.q_index]
            q_no = game.q_index + 1
            game.q_started = time.monotonic()
            shuffle = bool(self.cfg_get("shuffle_options", True))
            for p in game.players.values():
                p.has_answered = False
                p.prompt_q = 0  # 题面送达该玩家之后才允许作答
                p.order = list(range(len(q.options)))
                if shuffle:
                    random.shuffle(p.order)

            # 定时器等题面全部送达后再启动（见下），否则排在后面的玩家会白白少几秒
            if game.timer is not None and game.timer is not asyncio.current_task():
                game.timer.cancel()
            game.timer = None

        # 锁外做网络发送，避免一条慢消息卡住整个状态机
        unreachable = []
        for p in self._participants(game):
            ok = await self.sender.send_private(p.user_id, self._question_text(game, p, q, q_no))
            if ok:
                # 记录这位玩家看到本题题面的时间：作答时间、以及"迟到回复"的归属都以它为准
                p.prompt_q = q_no
                p.prompt_wall = time.time()
                p.prompt_mono = time.monotonic()
            else:
                p.reachable = False
                unreachable.append(p.name)

        if unreachable:
            await self.sender.send_group(
                game.group_id,
                "⚠️ 以下玩家私聊发不过去，本局不再给他们发题：\n"
                + "、".join(unreachable)
                + "\n（请先添加机器人为好友）",
            )

        if not self._participants(game):
            async with self._lock:
                game.pushing = False
            await self.abort(game, "所有参赛者都收不到私聊，对局中止。")
            return

        # 题面已全部送达：结束"发题中"状态，启动定时器（给足完整作答时间），并检查是否已全员答完
        all_done = False
        async with self._lock:
            game.pushing = False
            if not self._alive(game) or game.phase != PHASE_RUNNING or game.q_index + 1 != q_no:
                return
            all_done = all(x.has_answered for x in self._participants(game))
            if not all_done and game.timer is None:
                game.timer = asyncio.create_task(self._timer(game, q_no))

        if bool(self.cfg_get("announce_question_sent", True)):
            await self.sender.send_group(
                game.group_id, f"📝 第 {q_no}/{game.total} 题已私聊发出，限时 {game.time_limit} 秒。"
            )

        if all_done:
            asyncio.create_task(self._advance(game))

    def _question_text(self, game: Game, p: Player, q, q_no: int) -> str:
        lines = [
            f"📝 第 {q_no}/{game.total} 题 · 限时 {game.time_limit} 秒",
            f"【{game.bank_name}】",
            "",
            q.question,
            "",
        ]
        for i, orig in enumerate(p.order):
            lines.append(f"{LETTERS[i]}. {q.options[orig]}")
        lines += ["", "请直接回复 A / B / C / D（或 1-4）作答"]
        return "\n".join(lines)

    async def _timer(self, game: Game, q_no: int) -> None:
        try:
            # 多留 0.6 秒，与 handle_answer 里的超时容差一致
            await asyncio.sleep(game.time_limit + 0.6)
        except asyncio.CancelledError:
            return
        if game.phase != PHASE_RUNNING or game.q_index + 1 != q_no:
            return
        await self._advance(game)

    # ------------------------------------------------------------------ 收答案
    @staticmethod
    def _parse_choice(text: str, option_count: int) -> Optional[int]:
        t = text.strip().upper().replace("．", ".").replace("、", "")
        if not t:
            return None
        # 允许 "A" / "a" / "A." / "选A" / "1" / "2"
        for ch in t:
            if ch in LETTERS[:option_count]:
                return LETTERS.index(ch)
            if ch.isdigit() and 1 <= int(ch) <= option_count:
                return int(ch) - 1
        return None

    async def handle_answer(
        self, uid: str, text: str, send_wall: Optional[float] = None
    ) -> Tuple[bool, Optional[str]]:
        """处理一条私聊消息。返回 (是否由本插件接管, 回复文本)。

        send_wall：这条消息原本的发出时间（墙钟，秒）。延迟送达的回复必须按它
        "当时看到的是哪一题"来判断，不能顺延成下一题的答案；拿不到时按当前时间处理。
        """
        game = self.game_of_user(uid)
        if game is None or game.phase not in (PHASE_RUNNING, PHASE_BETWEEN):
            return False, None

        p = game.players[str(uid)]
        raw = (text or "").strip()
        if not raw or raw.startswith("/") or raw.startswith("／"):
            return False, None  # 让指令正常走，不拦截

        send_wall = float(send_wall) if send_wall else time.time()
        q_no = game.q_index + 1

        if game.phase == PHASE_BETWEEN:
            return True, f"⏱ 第 {q_no} 题已经结束了，下一题马上就来，稍等一下～"

        # 本题题面是否已经送到这位玩家手里（发题过程中 / 还没轮到他就先别收答案）
        if p.prompt_q != q_no:
            return True, f"📨 第 {q_no} 题的题面还没发到你这里，稍等一下再作答～"

        # 消息是在"本题题面送达"之前发出的 → 它回答的是更早的一题，绝不能算到本题头上
        if send_wall + 1.5 < p.prompt_wall:
            self._log_info(
                f"忽略迟到回复 uid={uid} 消息发出提前 {p.prompt_wall - send_wall:.1f}s，"
                f"当前第 {q_no} 题，未计入"
            )
            return True, (
                f"⚠️ 这条回复是在第 {q_no} 题发出来之前发的，应该是上一题的作答，不计入第 {q_no} 题。\n"
                f"请重新回答第 {q_no} 题：直接回复 A / B / C / D（或 1-4）。"
            )

        q = game.questions[game.q_index]
        choice = self._parse_choice(raw, len(q.options))
        if choice is None:
            return True, f"没看懂「{raw[:20]}」，请回复 A / B / C / D（或 1-4）作答。"

        # 用时优先按消息发出时间算（不受插件处理延迟影响），数值不合理时退回本地时钟
        used = send_wall - p.prompt_wall
        if not (0.0 <= used <= game.time_limit + 2.0):
            used = max(0.0, time.monotonic() - p.prompt_mono)
        used = max(0.0, used)

        async with self._lock:
            if game.phase != PHASE_RUNNING:
                return True, "这一题已经结束了，等下一题吧。"
            if p.prompt_q != q_no:
                return True, f"📨 第 {q_no} 题的题面还没发到你这里，稍等一下再作答～"
            if p.has_answered:
                return True, "这道题你已经答过了，等下一题吧～"
            if used > game.time_limit + 0.6:
                return True, "⏱ 超过本题限时了，本题不计分，下一题马上来～"

            picked = p.order[choice]
            correct = picked == q.answer
            gained = 0
            if correct:
                p.streak += 1
                p.best_streak = max(p.best_streak, p.streak)
                p.correct += 1
                gained = self._calc_score(p.streak, used, game.time_limit)
                p.score += gained
            else:
                p.streak = 0
            p.answered += 1
            p.total_time += used
            p.has_answered = True
            p.records.append(AnswerRecord(q_no, choice, correct, used, gained))

            # 发题过程中（还有玩家没收全题面）先不判定"全员答完"，发完后 _push_question 会补判
            all_done = (not game.pushing) and all(
                x.has_answered for x in self._participants(game)
            )
            reply = self._receipt(game, p, q, choice, correct, gained, used)

            if all_done and game.timer is not None:
                game.timer.cancel()
                game.timer = None

        if all_done:
            asyncio.create_task(self._advance(game))
        return True, reply

    def _calc_score(self, streak: int, used: float, limit: int) -> int:
        base = int(self.cfg_get("base_score", 100))
        speed_max = int(self.cfg_get("speed_bonus", 50))
        streak_unit = int(self.cfg_get("streak_bonus", 10))
        streak_cap = int(self.cfg_get("streak_bonus_cap", 5))
        speed = int(round(speed_max * max(0.0, limit - used) / limit)) if limit > 0 else 0
        bonus = min(max(streak - 1, 0), streak_cap) * streak_unit
        return base + speed + bonus

    def _receipt(self, game: Game, p: Player, q, choice: int, correct: bool, gained: int, used: float) -> str:
        picked_text = f"{LETTERS[choice]}. {q.options[p.order[choice]]}"
        # 正确答案必须换算成这位玩家自己看到的字母（每人的选项顺序是打乱的）
        correct_letter = LETTERS[p.order.index(q.answer)]
        answer_text = f"{correct_letter}. {q.options[q.answer]}"
        lines = []
        if correct:
            lines.append(f"✅ 回答正确！+{gained} 分（用时 {used:.1f} 秒）")
        else:
            lines.append(f"❌ 回答错误（用时 {used:.1f} 秒）")
            lines.append(f"你选了：{picked_text}")
            lines.append(f"正确答案：{answer_text}")
        if q.explanation:
            lines.append(f"💡 {q.explanation}")
        lines.append(f"当前 {p.score} 分 · 连对 {p.streak}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 推进
    async def _advance(self, game: Game) -> None:
        async with self._lock:
            if game.phase != PHASE_RUNNING or not self._alive(game):
                return
            game.phase = PHASE_BETWEEN
            q = game.questions[game.q_index]
            q_no = game.q_index + 1
            stats = self._close_question(game, q, q_no)
            game.per_question.append(stats)
            has_more = q_no < game.total
            # 定时器自己触发推进时不能 cancel 自己，否则推进会被中途打断
            if game.timer is not None and game.timer is not asyncio.current_task():
                game.timer.cancel()
            game.timer = None

        # 每题结果播报默认关闭：群里看不到题，播报只会刷屏；每题对错已经在私聊回执里给了
        if bool(self.cfg_get("report_question_result", False)):
            await self.sender.send_group(game.group_id, self._question_report(game, stats))

        if not has_more:
            await self._finish(game)
            return
        await asyncio.sleep(float(self.cfg_get("question_gap", 3)))
        await self._push_question(game)

    def _close_question(self, game: Game, q, q_no: int) -> dict:
        """把超时未作答的玩家记为错，并汇总本题统计。"""
        answered = 0
        correct = 0
        fastest = None
        for p in self._participants(game):
            if not p.has_answered:
                p.streak = 0
                p.answered += 1
                p.total_time += game.time_limit
                p.records.append(AnswerRecord(q_no, None, False, float(game.time_limit), 0))
                continue
            answered += 1
            rec = p.records[-1]
            if rec.correct:
                correct += 1
                if fastest is None or rec.time_used < fastest[1]:
                    fastest = (p.name, rec.time_used)
        return {
            "q_no": q_no,
            "players": len(self._participants(game)),
            "answered": answered,
            "correct": correct,
            "fastest": fastest,
            # 群里看不到题、且每人选项顺序不同，所以群播报只写答案文本，不带字母
            "answer_text": q.options[q.answer],
            "explanation": q.explanation,
            "question": q.question,
        }

    def _question_report(self, game: Game, stats: dict) -> str:
        lines = [
            f"📢 第 {stats['q_no']}/{game.total} 题结束：{stats['correct']}/{stats['players']} 人答对"
        ]
        if stats["fastest"]:
            lines.append(f"⚡ 最快：{stats['fastest'][0]}（{stats['fastest'][1]:.1f} 秒）")
        if bool(self.cfg_get("reveal_answer_in_group", True)):
            lines.append(f"✅ 正确答案：{stats['answer_text']}")
            if stats["explanation"]:
                lines.append(f"💡 {stats['explanation']}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 结算
    async def _finish(self, game: Game) -> None:
        async with self._lock:
            game.phase = PHASE_FINISHED
            if not self._alive(game):
                return
            if game.timer is not None and game.timer is not asyncio.current_task():
                game.timer.cancel()
            game.timer = None
            ranking = sorted(
                self._participants(game),
                key=lambda p: (-p.score, -p.correct, p.total_time),
            )
            best = ranking[0].score if ranking else 0
            winners = {p.user_id for p in ranking if p.score == best and best > 0}
            finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            payload = [
                {
                    "uid": p.user_id,
                    "name": p.name,
                    "score": p.score,
                    "correct": p.correct,
                    "answered": p.answered,
                    "best_streak": p.best_streak,
                    "time": round(p.total_time, 2),
                    "win": p.user_id in winners,
                }
                for p in ranking
            ]
            try:
                self.store.record_game(
                    group_id=game.group_id,
                    bank_id=game.bank_id,
                    bank_name=game.bank_name,
                    total=game.total,
                    players=payload,
                    per_question=[
                        {"q_no": s["q_no"], "correct": s["correct"], "players": s["players"]}
                        for s in game.per_question
                    ],
                    finished_at=finished_at,
                )
            except Exception as e:
                self._log_error("保存战绩失败", e)

            self.games.pop(game.group_id, None)

        await self.sender.send_group(game.group_id, self._final_text(game, ranking, winners))

        for idx, p in enumerate(ranking, start=1):
            await self.sender.send_private(
                p.user_id, self._personal_summary(game, p, idx, len(ranking))
            )

    def _final_text(self, game: Game, ranking, winners) -> str:
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"🏁 本局结束 · 题库「{game.bank_name}」"]
        for i, p in enumerate(ranking):
            prefix = medals[i] if i < len(medals) else f"{i + 1}."
            mark = " 👑" if p.user_id in winners else ""
            lines.append(f"{prefix} {p.name}　{p.score} 分 · 答对 {p.correct}/{game.total}{mark}")
        if winners:
            names = "、".join(p.name for p in ranking if p.user_id in winners)
            lines.append(f"🎉 本局冠军：{names}")
        return "\n".join(lines)

    def _personal_summary(self, game: Game, p: Player, rank: int, count: int) -> str:
        lines = [
            f"📋 你的本局总结 · 题库「{game.bank_name}」",
            f"得分 {p.score} · 排名 {rank}/{count} · 答对 {p.correct}/{game.total} · 最高连对 {p.best_streak}",
            "",
        ]
        for rec in p.records:
            if rec.picked is None:
                lines.append(f"第 {rec.q_no} 题：⏱ 未作答")
            elif rec.correct:
                lines.append(f"第 {rec.q_no} 题：✅ +{rec.gained}")
            else:
                lines.append(f"第 {rec.q_no} 题：❌ 你选 {LETTERS[rec.picked]}")
        lines += ["", "—— 历史累计 ——", self.store.format_user(p.user_id, p.name)]
        return "\n".join(lines)

    # ------------------------------------------------------------------ 中止
    async def abort(self, game: Game, reason: str) -> None:
        if game.timer is not None and game.timer is not asyncio.current_task():
            game.timer.cancel()
        game.timer = None
        game.phase = PHASE_FINISHED
        self.games.pop(game.group_id, None)
        await self.sender.send_group(game.group_id, f"🛑 {reason}")

    # ------------------------------------------------------------------ 展示
    def signup_text(self, game: Game) -> str:
        return "\n".join(
            [
                "🎯 答题对局已开启！",
                f"题库：{game.bank_name}",
                f"规则：共 {game.total} 题 · 每题 {game.time_limit} 秒 · 全员答完立刻推进",
                "",
                "报名：/答题 报名",
                "换题库（任何人都可以）：/答题 题库 <编号或名称>",
                "开考：/答题 发题",
                "查看全部题库：/答题 题库",
            ]
        )

    def status_text(self, game: Game) -> str:
        players = self._participants(game)
        names = "、".join(p.name for p in players) or "（暂无）"
        phase_map = {
            PHASE_SIGNUP: "报名中",
            PHASE_RUNNING: f"进行中 · 第 {game.q_index + 1}/{game.total} 题",
            PHASE_BETWEEN: "题间休息",
            PHASE_FINISHED: "已结束",
        }
        return "\n".join(
            [
                f"📊 对局状态：{phase_map.get(game.phase, game.phase)}",
                f"题库：{game.bank_name}",
                f"发起人：{game.host_name}",
                f"参赛（{len(players)} 人）：{names}",
            ]
        )

    def bank_list_text(self) -> str:
        banks = self.banks.list_banks()
        if not banks:
            return "📚 还没有任何题库，请把 JSON 题库放到 data/banks/ 目录。"

        total = sum(len(b.questions) for b in banks)
        lines = [f"📚 可用题库（{len(banks)} 个 · 共 {total} 题）"]
        for i, b in enumerate(banks, start=1):
            line = f"{i}. {b.name}｜{len(b.questions)} 题"
            if self.memory is not None:
                try:
                    cov = self.memory.covered(b.id, [q.qid for q in b.questions])
                    if cov > 0:
                        line += f"（已出 {cov}）"
                except Exception:
                    pass
            lines.append(line)
        lines.append("")
        lines.append("指定题库：/答题 题库 编号或名称")
        lines.append("例如：/答题 题库 1　/答题 题库 动漫")
        return "\n".join(lines)

    @staticmethod
    def _log_error(msg: str, e: Exception) -> None:
        try:
            from astrbot.api import logger

            logger.error(f"[quiz_arena] {msg}: {e}")
        except Exception:
            pass

    @staticmethod
    def _log_info(msg: str) -> None:
        try:
            from astrbot.api import logger

            logger.info(f"[quiz_arena] {msg}")
        except Exception:
            pass
