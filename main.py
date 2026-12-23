"""AstrBot 群内答题小游戏插件入口。

玩法：群内报名 → 群内选择题库 → 机器人私聊发题、玩家私聊作答 → 群内公布结果 → 累计历史分数。

指令不走 AstrBot 的指令组，而是自己解析消息（见 quiz_arena_core/parser.py），
这样裸 `/答题` 不会报"参数不足"，也不会出现"怎么输都绕回 /答题"的死循环。

群内：
  /答题                  开启报名（发起人自动报名）
  /答题 开始 [题库]      同上，可顺带指定题库
  /答题 报名             参加本局（没有对局时自动开启）
  /答题 取消报名         报名阶段退出
  /答题 题库             列出全部题库
  /答题 题库 <编号|名称>  指定本局题库（任何人都可以；没有对局时自动开启）
  /答题 发题             结束报名，立即开考
  /答题 状态             查看本群对局进度
  /答题 结束             发起人或管理员中止对局
  /答题 重置             管理员强制清空本群对局
  /答题 导入             管理员同步 WebUI 上传的自定义题库并查看结果
通用：
  /答题 战绩 [@某人]     历史战绩
  /答题 排行 [题库]      排行榜
  /答题 帮助             玩法说明

私聊里直接回复 A / B / C / D（或 1-4）作答。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

try:  # AstrBot v4.30.0 及以上
    from astrbot.api.util import get_astrbot_data_path
except ImportError:  # 旧版本
    from astrbot.core.utils.astrbot_path import get_astrbot_data_path

try:  # 正常作为包加载
    from .quiz_arena_core import parser
    from .quiz_arena_core.bank import BankManager
    from .quiz_arena_core.custom_banks import SyncReport, custom_dir as custom_bank_dir, sync_custom_banks
    from .quiz_arena_core.engine import QuizEngine, SendTimeEstimator
    from .quiz_arena_core.memory import QuestionMemory
    from .quiz_arena_core.ratelimit import DEFAULT_TARGET_COUNT, SAFE_COUNT, adjust_rate_limit, sync_running_stages
    from .quiz_arena_core.sender import Sender
    from .quiz_arena_core.store import ScoreStore
except ImportError:  # 兜底：把插件目录加入 sys.path
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from quiz_arena_core import parser
    from quiz_arena_core.bank import BankManager
    from quiz_arena_core.custom_banks import SyncReport, custom_dir as custom_bank_dir, sync_custom_banks
    from quiz_arena_core.engine import QuizEngine, SendTimeEstimator
    from quiz_arena_core.memory import QuestionMemory
    from quiz_arena_core.ratelimit import DEFAULT_TARGET_COUNT, SAFE_COUNT, adjust_rate_limit, sync_running_stages
    from quiz_arena_core.sender import Sender
    from quiz_arena_core.store import ScoreStore

PLUGIN_NAME = "astrbot_plugin_quiz_arena"

HELP_TEXT = """🎯 答题小游戏
群内报名 → 机器人私聊发题 → 私聊作答 → 群内公布结果 → 累计历史总分

【群内】
/答题                开启报名（发起人自动报名）
/答题 报名           参加本局
/答题 取消报名       报名阶段退出
/答题 题库           查看全部题库
/答题 题库 <编号>    指定本局题库（任何人都可以）
/答题 发题           结束报名，立即开考
/答题 状态           查看对局进度
/答题 结束           发起人或管理员中止对局
/答题 重置           管理员重置本群对局
/答题 导入           管理员同步并查看自定义题库
【通用】
/答题 战绩 [@某人]   历史战绩
/答题 排行 [题库]    排行榜
【私聊】
收到题目后直接回复 A / B / C / D（或 1-4）作答。"""


class QuizArenaPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config

        plugin_dir = Path(__file__).resolve().parent
        name = getattr(self, "name", None) or PLUGIN_NAME
        data_dir = Path(get_astrbot_data_path()) / "plugin_data" / name
        data_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = data_dir
        self._custom_dir = custom_bank_dir(data_dir)
        self._custom_report = SyncReport()

        bank_dirs = [plugin_dir / "data" / "banks"]
        for extra in self.config.get("extra_bank_dirs", []) or []:
            bank_dirs.append(Path(str(extra)).expanduser())
        bank_dirs.append(self._custom_dir)

        self.banks = BankManager(bank_dirs)
        self._sync_custom_banks(announce_loaded=True)
        self.banks.reload()
        self.store = ScoreStore(
            data_dir / "scores.json",
            keep_games=int(self.config.get("history_keep", 100)),
        )
        self.sender = Sender(context, send_interval=float(self.config.get("send_interval", 0.4)))
        self.memory = QuestionMemory(data_dir / "question_stats.json")
        self.engine = QuizEngine(
            self.sender, self.banks, self.store, self.config, memory=self.memory
        )
        self.send_time = SendTimeEstimator()
        self._relax_rate_limit()

        prefixes = self.config.get("command_prefixes", []) or []
        self.prefixes = [str(p) for p in prefixes] or parser.DEFAULT_PREFIXES

        logger.info(
            f"[quiz_arena] 已加载 {len(self.banks.list_banks())} 个题库："
            + "、".join(b.id for b in self.banks.list_banks())
        )
        for err in self.banks.errors:
            logger.warning(f"[quiz_arena] 题库问题：{err}")

    # ------------------------------------------------------------------ 工具
    def _relax_rate_limit(self) -> None:
        """AstrBot 默认会话限流（60 秒 30 条，stall 排队）会把答题私聊延迟到下一题。

        启动时把所有配置档的 rate_limit.count 调高，并同步运行中的限流阶段实例。
        可在插件配置里用「自动放宽限流」关掉。
        """
        try:
            base_cfg = self.context.get_config()
        except Exception as e:
            logger.debug(f"[quiz_arena] 读取全局配置失败，跳过限流检查：{e}")
            return

        enabled = bool(self.config.get("auto_relax_rate_limit", True))
        cfgs = [base_cfg]
        try:
            confs = getattr(getattr(self.context, "astrbot_config_mgr", None), "confs", None)
            if isinstance(confs, dict):
                cfgs += [c for c in confs.values() if c is not base_cfg]
        except Exception:
            pass

        targets = []
        for cfg in cfgs:
            try:
                info = adjust_rate_limit(cfg, apply=enabled)
            except Exception:
                continue
            count = info.get("count")
            if count and int(count) > 0 and int(count) < SAFE_COUNT:
                targets.append((cfg, info))
        if not targets:
            return

        info0 = targets[0][1]
        if not enabled:
            logger.warning(
                f"[quiz_arena] AstrBot 会话限流 count={info0.get('count')} 偏小"
                f"（{info0.get('time')} 秒窗口，策略 {info0.get('strategy')}），"
                "答题私聊可能被延迟到下一题才处理；"
                "建议在 WebUI → 平台设置 → 速率限制 把上限调大（或设为 0 关闭），"
                "或在插件配置开启「自动放宽限流」。"
            )
            return

        for cfg, info in targets:
            if not info.get("changed"):
                continue
            try:
                save = getattr(cfg, "save_config", None)
                if callable(save):
                    save()
            except Exception as e:
                logger.warning(f"[quiz_arena] 限流设置保存失败（本次运行内仍生效）：{e}")

        live = sync_running_stages(DEFAULT_TARGET_COUNT)
        logger.warning(
            f"[quiz_arena] 检测到 AstrBot 会话限流 count={info0.get('count')}"
            f"（{info0.get('time')} 秒窗口，策略 {info0.get('strategy')}），"
            f"已自动调高到 {info0.get('target')}（运行中的限流器 {live} 个即时生效）。"
            "否则答题私聊会被框架排队，出现「答了没反应 / 算到下一题」。"
            "可在插件配置关闭「自动放宽限流」。"
        )

    def _group_allowed(self, group_id: str) -> bool:
        allowed = self.config.get("allowed_groups", []) or []
        if not allowed:
            return True
        return str(group_id) in {str(g) for g in allowed}

    def _is_admin(self, event: AstrMessageEvent) -> bool:
        uid = str(event.get_sender_id())
        if uid in {str(a) for a in (self.config.get("admins", []) or [])}:
            return True
        try:
            return bool(event.is_admin())
        except Exception:
            return False

    def _reserved_bank_ids(self) -> set:
        """内置题库 + extra_bank_dirs 的 id；自定义上传题库不能与它们重名。"""
        custom_root = self._custom_dir.resolve(strict=False)
        ids = set()
        for bank in self.banks.list_banks():
            try:
                Path(bank.path).resolve(strict=False).relative_to(custom_root)
                continue  # custom_banks/ 里的是上次同步的副本，不算保留 id
            except ValueError:
                pass
            ids.add(bank.id)
        return ids

    def _sync_custom_banks(self, announce_loaded: bool = False):
        """把 WebUI 上传的题库同步到 custom_banks/，返回 SyncReport。"""
        try:
            report = sync_custom_banks(
                self.data_dir,
                self.config.get("custom_bank_files", []),
                self._reserved_bank_ids(),
            )
        except Exception as e:  # 自定义题库出问题不能影响主插件启动
            report = SyncReport()
            report.errors.append(f"同步自定义题库异常：{e}")
        self._custom_report = report

        if announce_loaded or report.changed:
            for bid, name, count in report.imported:
                logger.info(f"[quiz_arena] 已导入自定义题库：{name}（{bid}，{count} 题）")
            for rid in report.removed:
                logger.info(f"[quiz_arena] 已下架自定义题库：{rid}")
        for err in report.errors[:8]:
            logger.warning(f"[quiz_arena] 自定义题库：{err}")
        if len(report.errors) > 8:
            logger.warning(
                f"[quiz_arena] 自定义题库另有 {len(report.errors) - 8} 条问题，"
                "管理员发 /答题 导入 查看"
            )
        return report

    def _reload_banks(self) -> None:
        self._sync_custom_banks()
        self.banks.reload()
        for err in self.banks.errors:
            logger.warning(f"[quiz_arena] 题库问题：{err}")

    def _custom_import_text(self) -> str:
        report = self._custom_report
        lines = []
        if report.imported:
            lines.append(f"✅ 已导入 {len(report.imported)} 个自定义题库：")
            lines.extend(f"· {name}（{bid}，{count} 题）" for bid, name, count in report.imported)
        if report.removed:
            lines.append(
                f"🗑 已下架 {len(report.removed)} 个自定义题库：{'、'.join(report.removed)}"
            )
        if report.errors:
            lines.append(f"⚠️ {len(report.errors)} 条问题未导入：")
            lines.extend(f"· {err}" for err in report.errors[:6])
            if len(report.errors) > 6:
                lines.append(f"· 另有 {len(report.errors) - 6} 条，详见 AstrBot 日志")
        if not lines:
            return (
                "当前没有上传自定义题库。\n"
                "在 WebUI → 插件 → 答题竞技场 → 配置 →「上传自定义题库」上传 JSON，"
                "点「保存并关闭」后再发 /答题 导入。"
            )
        return "\n".join(lines)

    def _ensure_game(self, event: AstrMessageEvent, bank_key: str = ""):
        """拿到本群对局；没有就自动开启一场报名。返回 (game, 错误文本)。"""
        group_id = event.get_group_id()
        game = self.engine.get_game(group_id)
        if game is not None:
            return game, None
        if not self._group_allowed(group_id):
            return None, "本群未在插件的白名单里，无法开启对局。"
        self.sender.bind(event)
        return self.engine.create_game(
            group_id,
            event.unified_msg_origin,
            event.get_sender_id(),
            event.get_sender_name() or str(event.get_sender_id()),
            bank_key,
        )

    async def _join_player(self, event: AstrMessageEvent, game):
        """报名并私聊确认。返回 (是否成功, 群内回复文本)。"""
        uid = str(event.get_sender_id())
        name = event.get_sender_name() or uid
        ok, err = self.engine.join(game, uid, name)
        if not ok:
            return False, err

        self.sender.bind(event)
        sent = await self.sender.send_private(
            uid,
            f"✅ 报名成功！\n题库：{game.bank_name}\n"
            f"共 {game.total} 题，每题 {game.time_limit} 秒，全员答完立刻推进。\n"
            "开考后题目会私聊发给你，直接回复 A / B / C / D 作答即可。",
        )
        if not sent:
            # 私聊不通就回滚报名，避免出现"报上了但收不到题"的幽灵玩家
            self.engine.leave(game, uid)
            return False, (
                f"⚠️ {name} 报名失败：机器人私聊发不过去。\n"
                "请先添加机器人为好友，再发一次 /答题 报名。"
            )
        return True, f"✅ {name} 报名成功，题目会私聊发给你。"

    # ------------------------------------------------------------------ 指令分发
    async def _dispatch(self, event: AstrMessageEvent, action: str, arg: str):
        """处理一条答题指令，返回要回复的文本；返回 None 表示不拦截。"""
        group_id = event.get_group_id()
        in_group = bool(group_id)

        if action in ("stats", "rank", "help"):
            return await self._dispatch_common(event, action, arg)

        if not in_group:
            return "请在群聊里操作（战绩、排行、帮助可以直接私聊发）。"

        if action in ("bare", "start"):
            game = self.engine.get_game(group_id)
            created = False
            if game is None:
                game, err = self._ensure_game(event, arg)
                if err:
                    return err
                created = True

            if not created:
                if game.phase != "signup":
                    return self.engine.status_text(game) + "\n\n对局已在进行中。"
                if arg:
                    return await self._set_bank(event, game, arg)
                return self.engine.status_text(game) + "\n\n报名中：/答题 报名　开考：/答题 发题"

            text = self.engine.signup_text(game)
            if self.config.get("auto_join_host", True):
                ok, join_msg = await self._join_player(event, game)
                text += "\n\n" + join_msg
            return text

        if action == "import":
            if not self._is_admin(event):
                return "只有管理员可以导入自定义题库。"
            self._reload_banks()
            return self._custom_import_text()

        if action == "join":
            game, err = self._ensure_game(event)
            if err:
                return err
            ok, msg = await self._join_player(event, game)
            if ok and game.phase == "signup":
                msg += f"\n当前报名 {self.engine.participant_count(game)} 人，发送 /答题 发题 开考。"
            return msg

        if action == "leave":
            game = self.engine.get_game(group_id)
            if game is None:
                return "本群没有进行中的对局。"
            ok, err = self.engine.leave(game, event.get_sender_id())
            return err if not ok else "已取消报名。"

        if action == "bank":
            self._reload_banks()
            if not arg:
                text = self.engine.bank_list_text()
                if self._custom_report.errors:
                    text += (
                        f"\n\n⚠️ 有 {len(self._custom_report.errors)} 条自定义题库问题未导入，"
                        "管理员发 /答题 导入 查看原因。"
                    )
                return text
            game, err = self._ensure_game(event)
            if err:
                return err
            return await self._set_bank(event, game, arg)

        if action == "go":
            game = self.engine.get_game(group_id)
            if game is None:
                return "本群还没有对局，先发 /答题 开启报名。"
            self.sender.bind(event)
            ok, err = await self.engine.start(game)
            if not ok:
                return err
            return "已开考，题目已私聊发出。"

        if action == "status":
            game = self.engine.get_game(group_id)
            if game is None:
                return "本群没有进行中的对局，发 /答题 开启报名。"
            return self.engine.status_text(game)

        if action == "stop":
            game = self.engine.get_game(group_id)
            if game is None:
                return "本群没有进行中的对局。"
            if str(event.get_sender_id()) != game.host_id and not self._is_admin(event):
                return "只有发起人或管理员可以结束对局。"
            name = event.get_sender_name() or str(event.get_sender_id())
            await self.engine.abort(game, f"对局被 {name} 手动结束，本局不计分。")
            return None  # abort 已经群内播报

        if action == "reset":
            if not self._is_admin(event):
                return "只有管理员可以使用重置。"
            game = self.engine.get_game(group_id)
            if game is None:
                return "本群没有进行中的对局。"
            await self.engine.abort(game, "对局已被管理员重置，本局不计分。")
            return None

        return None

    async def _set_bank(self, event: AstrMessageEvent, game, key: str) -> str:
        ok, bank, err = self.engine.set_bank(game, key)
        if not ok:
            return err
        name = event.get_sender_name() or str(event.get_sender_id())
        return f"📚 {name} 把本局题库设为「{bank.name}」（共 {len(bank.questions)} 题）。"

    async def _dispatch_common(self, event: AstrMessageEvent, action: str, arg: str):
        if action == "help":
            return HELP_TEXT

        if action == "stats":
            uid = str(event.get_sender_id())
            name = event.get_sender_name() or uid
            try:
                for seg in event.get_messages():
                    if isinstance(seg, Comp.At) and seg.qq:
                        uid = str(seg.qq)
                        name = str(getattr(seg, "name", "") or uid)
                        break
            except Exception:
                pass
            return self.store.format_user(uid, name)

        if action == "rank":
            bank_id = None
            if arg:
                resolved = self.banks.resolve(arg)
                if resolved is None:
                    return "没找到这个题库，发 /答题 题库 看看有哪些。"
                bank_id = resolved.id
            top = max(1, int(self.config.get("ranking_top", 10)))
            return self.store.ranking(bank_id, top)

        return None

    # ------------------------------------------------------------------ 统一消息入口
    @filter.event_message_type(filter.EventMessageType.ALL, priority=100)
    async def on_message(self, event: AstrMessageEvent):
        """自己解析「答题」指令，并接收私聊里的作答。"""
        text = event.message_str or ""

        parsed = parser.parse(text, self.prefixes)
        if parsed is not None:
            action, arg = parsed
            reply = await self._dispatch(event, action, arg)
            if reply is None:
                event.stop_event()
                return
            yield event.plain_result(reply)
            event.stop_event()
            return

        if event.get_group_id():
            return  # 群里的普通聊天不管

        uid = str(event.get_sender_id())
        self.sender.remember_private(uid, event.unified_msg_origin)
        handled, reply = await self.engine.handle_answer(
            uid, text, send_wall=self.send_time(event)
        )
        if not handled:
            return  # 不在答题中，放行给其它插件 / AI
        if reply:
            yield event.plain_result(reply)
        event.stop_event()

    # ------------------------------------------------------------------ 生命周期
    async def terminate(self):
        """插件卸载/重载时收尾：停掉所有定时器，避免悬挂任务。"""
        for game in list(self.engine.games.values()):
            if game.timer is not None:
                game.timer.cancel()
                game.timer = None
        self.engine.games.clear()
        try:
            self.store.save()
        except Exception as e:
            logger.warning(f"[quiz_arena] 保存战绩失败：{e}")
