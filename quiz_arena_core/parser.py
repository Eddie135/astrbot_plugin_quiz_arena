"""指令解析（纯标准库，可离线测试）。

不再使用 AstrBot 的指令组 + 参数解析，改为自己解析消息文本，原因：
1. 裸 `/答题` 会被指令组判成"参数不足"并打印指令树，玩家怎么输都绕回 `/答题`；
2. 题库名里可能有空格或特殊符号，框架的参数解析会把它们切碎。

支持的写法（唤醒前缀可省略）：
    /答题              开启报名
    /答题 开始 [题库]
    /答题开始           不带空格也可以
    答题 报名
    /答题 题库 2
    /答题 题库 测试 二次元   （题库名含空格也能吃全）
    /答题 导入              （管理员：同步 WebUI 上传的自定义题库）

只有当消息以"答题"开头、且后面跟的是已知子指令时才返回，否则返回 None 不拦截，
避免把"答题游戏真好玩"这类普通聊天吃掉。
"""

from __future__ import annotations

from typing import Optional, Tuple

# 常见的唤醒前缀，按需可在配置里覆盖
DEFAULT_PREFIXES = ["/", "／", "!", "！", "。", ".", "#", "?", "？", "、"]

# (关键词, 动作)，按关键词长度降序匹配，避免"取消报名"被"报名"抢先命中
_KEYWORDS = [
    ("取消报名", "leave"),
    ("导入题库", "import"),
    ("同步题库", "import"),
    ("导入", "import"),
    ("同步", "import"),
    ("退出报名", "leave"),
    ("换题库", "bank"),
    ("排行榜", "rank"),
    ("开始", "start"),
    ("开局", "start"),
    ("开启", "start"),
    ("报名", "join"),
    ("参加", "join"),
    ("题库", "bank"),
    ("选库", "bank"),
    ("发题", "go"),
    ("开考", "go"),
    ("状态", "status"),
    ("进度", "status"),
    ("结束", "stop"),
    ("中止", "stop"),
    ("停止", "stop"),
    ("重置", "reset"),
    ("战绩", "stats"),
    ("成绩", "stats"),
    ("统计", "stats"),
    ("排行", "rank"),
    ("排名", "rank"),
    ("帮助", "help"),
    ("说明", "help"),
    ("help", "help"),
    ("?", "help"),
    ("？", "help"),
]

KEYWORDS = sorted(_KEYWORDS, key=lambda kv: -len(kv[0]))

TRIGGER = "答题"


def parse(text: str, prefixes=None) -> Optional[Tuple[str, str]]:
    """返回 (动作, 参数)；不是本插件的指令时返回 None。

    动作 "bare" 表示只发了"答题"，没有子指令。
    """
    if not text:
        return None
    t = text.strip()
    if not t:
        return None

    for p in prefixes or DEFAULT_PREFIXES:
        if t.startswith(p):
            t = t[len(p) :].strip()
            break

    if not t.startswith(TRIGGER):
        return None

    rest = t[len(TRIGGER) :].lstrip(" \t:：、")
    if not rest:
        return ("bare", "")

    for kw, action in KEYWORDS:
        if rest.startswith(kw):
            return (action, rest[len(kw) :].strip())
    return None
