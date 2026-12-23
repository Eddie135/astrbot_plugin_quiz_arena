"""数据模型：题目、玩家、单局对局。

只依赖标准库，方便离线测试。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional

# 对局阶段
PHASE_SIGNUP = "signup"      # 报名中，可改题库
PHASE_RUNNING = "running"    # 已发题，等待作答
PHASE_BETWEEN = "between"    # 两题之间的间隔
PHASE_FINISHED = "finished"  # 已结束


@dataclass
class Question:
    """一道单选题。answer 为原始选项索引（0 起）。"""

    qid: str
    question: str
    options: List[str]
    answer: int
    explanation: str = ""
    difficulty: int = 2
    tags: List[str] = field(default_factory=list)
    # 以下为可选的溯源字段（构建题库时写入；手写题库可省略）
    src: str = ""            # 来源标识，如 acg-simpleqa / cmmlu / opentdb / self
    source_url: str = ""     # 来源链接
    verified: bool = True    # 是否经过人工/交叉核验


@dataclass
class AnswerRecord:
    """玩家对某一道题的作答记录。"""

    q_no: int
    picked: Optional[int]  # 玩家看到的选项序号（0 起），None 表示未作答
    correct: bool
    time_used: float
    gained: int


@dataclass
class Player:
    user_id: str
    name: str
    score: int = 0
    streak: int = 0
    best_streak: int = 0
    correct: int = 0
    answered: int = 0
    total_time: float = 0.0
    reachable: bool = True          # 私聊是否可达
    has_answered: bool = False      # 当前题是否已作答
    order: List[int] = field(default_factory=list)  # 当前题玩家看到的选项顺序：字母位 -> 原始索引
    prompt_q: int = 0               # 最近一次成功私聊送达该玩家的题号（1 起，0 表示还没收到）
    prompt_wall: float = 0.0        # 送达该题题面时的墙钟时间（time.time）
    prompt_mono: float = 0.0        # 送达该题题面时的单调时钟（time.monotonic）
    records: List[AnswerRecord] = field(default_factory=list)


@dataclass
class Game:
    group_id: str
    group_umo: str
    host_id: str
    host_name: str
    bank_id: str
    bank_name: str
    total: int
    time_limit: int
    questions: List[Question] = field(default_factory=list)
    phase: str = PHASE_SIGNUP
    players: dict = field(default_factory=dict)
    q_index: int = -1
    q_started: float = 0.0
    pushing: bool = False           # 正在逐人私聊发题（发完之前不触发"全员答完"推进）
    timer: Any = None
    per_question: List[dict] = field(default_factory=list)
    started_at: str = ""
