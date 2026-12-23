"""消息发送抽象。

优先走 OneBot v11 原生 API（event.bot.send_private_msg / send_group_msg），
失败时回退到 AstrBot 的 context.send_message(unified_msg_origin, MessageChain)，
这样即使换到其它平台，只要能拿到会话 umo 也能发。

发送之间留一点间隔，避免触发平台频率限制。
"""

from __future__ import annotations

import asyncio
from typing import Optional


def _build_chain(text: str):
    from astrbot.api.event import MessageChain  # 延迟导入，方便离线测试

    return MessageChain().message(text)


class Sender:
    def __init__(self, context, send_interval: float = 0.4):
        self.context = context
        self.send_interval = float(send_interval)
        self.bot = None                      # OneBot 协议端实例
        self.private_umo: dict = {}          # uid -> 私聊 umo
        self.group_umo: dict = {}            # gid -> 群 umo

    # ------------------------------------------------------------------ 绑定
    def bind(self, event) -> None:
        """从任意事件里抓取 bot 实例和会话 umo。"""
        bot = getattr(event, "bot", None)
        if bot is not None:
            self.bot = bot
        gid = event.get_group_id()
        if gid:
            self.group_umo[str(gid)] = event.unified_msg_origin

    def remember_private(self, uid: str, umo: str) -> None:
        self.private_umo[str(uid)] = umo

    # ------------------------------------------------------------------ 发送
    async def send_private(self, uid: str, text: str) -> bool:
        uid = str(uid)
        last_err: object = "未知错误"
        # 1) OneBot 原生
        if self.bot is not None and hasattr(self.bot, "send_private_msg"):
            try:
                await self.bot.send_private_msg(user_id=int(uid), message=text)
                await asyncio.sleep(self.send_interval)
                return True
            except Exception as e:
                last_err = e
        # 2) AstrBot umo 通道
        umo = self.private_umo.get(uid)
        if umo:
            try:
                await self.context.send_message(umo, _build_chain(text))
                await asyncio.sleep(self.send_interval)
                return True
            except Exception as e:
                last_err = e
        else:
            last_err = "没有该用户的私聊会话记录"
        try:
            from astrbot.api import logger

            logger.warning(f"[quiz_arena] 私聊发送失败 uid={uid}: {last_err}")
        except Exception:
            pass
        return False

    async def send_group(self, gid: str, text: str) -> bool:
        gid = str(gid)
        last_err: object = "未知错误"
        if self.bot is not None and hasattr(self.bot, "send_group_msg"):
            try:
                await self.bot.send_group_msg(group_id=int(gid), message=text)
                await asyncio.sleep(self.send_interval)
                return True
            except Exception as e:
                last_err = e
        else:
            last_err = "没有可用的 bot 实例"
        umo = self.group_umo.get(gid)
        if umo:
            try:
                await self.context.send_message(umo, _build_chain(text))
                await asyncio.sleep(self.send_interval)
                return True
            except Exception as e:
                last_err = e
        try:
            from astrbot.api import logger

            logger.warning(f"[quiz_arena] 群消息发送失败 gid={gid}: {last_err}")
        except Exception:
            pass
        return False
