"""处理 AstrBot 会话限流对答题私聊的影响。

AstrBot 的 RateLimitStage 按会话（群 / 私聊）统计消息数，默认 60 秒 30 条、
策略 stall：超限后消息会被 sleep 排队，直到限流窗口滑动才一起放行。
答题时玩家在私聊里连续发 A/B/C/D，触发限流后作答会在下一题发出之后才被处理，
表现为"答了没反应 / 被算到下一题"。这里在插件启动时把全局限流上限调高。
"""

from __future__ import annotations

from typing import Any, Dict

# 调高到这个值，相当于 10 条/秒，对正常聊天等于不限制
DEFAULT_TARGET_COUNT = 600

# 低于这个值就认为可能影响答题（默认 30 太小）
SAFE_COUNT = 300


def adjust_rate_limit(cfg: Any, target: int = DEFAULT_TARGET_COUNT, apply: bool = True) -> Dict[str, Any]:
    """读取 platform_settings.rate_limit，必要时把 count 调到 target。

    只修改传入的 cfg（AstrBotConfig 是 dict 子类，原地修改即可被 save_config 保存）。
    返回 {"count", "time", "strategy", "target", "changed"}，不抛异常。
    """
    info: Dict[str, Any] = {
        "count": None,
        "time": None,
        "strategy": None,
        "target": target,
        "changed": False,
    }
    if not isinstance(cfg, dict):
        return info
    ps = cfg.get("platform_settings")
    if not isinstance(ps, dict):
        return info
    rl = ps.get("rate_limit")
    if not isinstance(rl, dict):
        return info
    info["time"] = rl.get("time")
    info["strategy"] = rl.get("strategy")
    try:
        count = int(rl.get("count", 0))
    except Exception:
        count = 0
    info["count"] = count
    # count <= 0 表示用户主动关闭了限流
    if count <= 0 or count >= target:
        return info
    if apply:
        rl["count"] = target
        info["changed"] = True
    return info


def sync_running_stages(target: int = DEFAULT_TARGET_COUNT) -> int:
    """把已经在运行的 RateLimitStage 实例的上限也改掉，返回改到的实例数。

    RateLimitStage 只在 initialize() 时把 count 拷进 self.rate_limit_count，
    所以光改配置文件要重启 AstrBot 才生效；这里顺手把运行中的实例同步一下，
    让插件重载后立即生效。
    """
    changed = 0
    try:
        import gc

        for obj in gc.get_objects():
            try:
                if type(obj).__name__ != "RateLimitStage":
                    continue
                old = getattr(obj, "rate_limit_count", 0) or 0
                if 0 < old < target:
                    obj.rate_limit_count = target
                    changed += 1
            except Exception:
                continue
    except Exception:
        pass
    return changed
