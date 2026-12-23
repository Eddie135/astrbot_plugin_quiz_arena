"""出题记忆：记录每道题被抽到的次数，让没出过的题优先、出得多的题少出。

存在插件数据目录的 question_stats.json（和 scores.json 同级）：

{
  "banks": {
    "anime": {
      "counts": {"anime_0001": 3, "anime_0002": 1},
      "recent": ["anime_0005", "anime_0009"]   // 上一局刚出过的题
    }
  }
}

抽题规则：
1) 没出过的题还够一局用 → 整局只从没出过的题里抽（新题严格优先）；
2) 新题不够 → 先把没出过的全放进来，剩余名额按权重从出过的题里抽：
   - 出过 c 次：权重 1 / (1 + c) ** decay   （decay=1 时 c=1 -> 0.5，c=2 -> 0.33 …）
   - 上一局刚出过：再乘 recent_penalty（默认 0.1），避免连着两局见到同一道题
这样新题会先出完，之后出得多的题自然降权，长期看各题出现次数自动趋于平均。
"""

from __future__ import annotations

import json
import os
import random
import tempfile
from pathlib import Path
from typing import Dict, List, Optional


class QuestionMemory:
    def __init__(
        self,
        path,
        decay: float = 1.0,
        recent_penalty: float = 0.1,
        recent_keep: int = 1,
    ):
        self.path = Path(path)
        self.decay = max(0.0, float(decay))
        self.recent_penalty = max(0.0, min(1.0, float(recent_penalty)))
        self.recent_keep = max(0, int(recent_keep))
        self.data: Dict[str, dict] = {"banks": {}}
        self.load()

    # ------------------------------------------------------------------ 读写
    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            banks = raw.get("banks") if isinstance(raw, dict) else None
            if isinstance(banks, dict):
                cleaned: Dict[str, dict] = {}
                for bank_id, st in banks.items():
                    if not isinstance(st, dict):
                        continue
                    counts = st.get("counts")
                    recent = st.get("recent")
                    cleaned[str(bank_id)] = {
                        "counts": {
                            str(k): int(v)
                            for k, v in (counts.items() if isinstance(counts, dict) else [])
                            if str(v).lstrip("-").isdigit() and int(v) > 0
                        },
                        "recent": [str(x) for x in recent] if isinstance(recent, list) else [],
                    }
                self.data["banks"] = cleaned
        except Exception:
            # 文件坏了就当没有记忆，下次保存会覆盖；不让插件因它起不来
            self.data["banks"] = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    # ------------------------------------------------------------------ 内部
    def _bank(self, bank_id: str, create: bool = False) -> Optional[dict]:
        bank_id = str(bank_id)
        banks = self.data.setdefault("banks", {})
        st = banks.get(bank_id)
        if st is None and create:
            st = {"counts": {}, "recent": []}
            banks[bank_id] = st
        return st

    # ------------------------------------------------------------------ 查询
    def seen_count(self, bank_id: str, qid: str) -> int:
        st = self._bank(bank_id)
        return int(st["counts"].get(str(qid), 0)) if st else 0

    def weight(self, bank_id: str, qid: str) -> float:
        """抽中该题的相对权重（越大越容易被抽到）。"""
        st = self._bank(bank_id)
        counts = st["counts"] if st else {}
        c = int(counts.get(str(qid), 0))
        w = 1.0 if c <= 0 else 1.0 / ((1.0 + c) ** self.decay)
        if st and qid in st["recent"]:
            w *= self.recent_penalty
        return max(w, 1e-9)

    def covered(self, bank_id: str, qids: Optional[List[str]] = None) -> int:
        """该题库已经出过的不同题目数（给定 qids 时只统计还在题库里的）。"""
        st = self._bank(bank_id)
        if not st:
            return 0
        counts = st["counts"]
        if qids is None:
            return sum(1 for v in counts.values() if v > 0)
        return sum(1 for q in qids if counts.get(str(q), 0) > 0)

    # ------------------------------------------------------------------ 抽题 / 记账
    def draw(
        self,
        bank,
        count: int,
        rng: Optional[random.Random] = None,
    ):
        """按记忆抽 count 道题（不重复；不够时循环补齐），不修改记忆。

        两层规则：
        1) 只要没出过的题还够填满这一局，就只从没出过的题里抽（严格优先新题）；
        2) 新题不够时，先把没出过的全放进去，剩下的名额从出过的题里按权重抽：
           出得越多权重越低，上一局刚出过的再额外降权（见 weight()）。
        """
        rng = rng or random
        pool = list(bank.questions)
        if not pool or count <= 0:
            return []
        st = self._bank(bank.id)
        counts = st["counts"] if st else {}
        unseen = [q for q in pool if int(counts.get(str(q.qid), 0)) <= 0]
        seen = [q for q in pool if int(counts.get(str(q.qid), 0)) > 0]

        k = min(count, len(pool))
        if len(unseen) >= k:
            chosen = rng.sample(unseen, k)
        else:
            chosen = list(unseen)
            need = k - len(chosen)
            if need > 0:
                rng.shuffle(seen)
                weights = [self.weight(bank.id, q.qid) for q in seen]
                chosen.extend(self._weighted_sample(seen, weights, need, rng))

        if count <= len(pool):
            return chosen
        out = list(chosen)
        while len(out) < count:
            extra = list(pool)
            rng.shuffle(extra)
            out.extend(extra)
        return out[:count]

    @staticmethod
    def _weighted_sample(items, weights, k: int, rng) -> list:
        """按权重不放回抽取 k 个（Efraimidis-Spirakis：key = u^(1/w)，取最大的 k 个）。"""
        keyed = []
        for item, w in zip(items, weights):
            u = rng.random()
            # u 可能为 0，用极小值兜底避免 0**(1/w)=0 导致永远抽不到（概率极低）
            u = max(u, 1e-12)
            keyed.append((u ** (1.0 / max(w, 1e-9)), item))
        keyed.sort(key=lambda x: -x[0])
        return [item for _, item in keyed[:k]]

    def record(self, bank_id: str, qids: List[str]) -> None:
        """记一局：本局抽到的题次数 +1，并记为本局 recent（供下一局降权）。"""
        if not qids:
            return
        st = self._bank(bank_id, create=True)
        counts = st["counts"]
        for qid in qids:
            qid = str(qid)
            counts[qid] = int(counts.get(qid, 0)) + 1
        if self.recent_keep > 0:
            st["recent"] = [str(q) for q in qids]
        else:
            st["recent"] = []
        self.save()
