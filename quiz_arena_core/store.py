"""历史分数持久化。

存放在 AstrBot 的 data/plugin_data/<插件名>/scores.json，
不放在插件目录，避免重装插件时数据丢失。

结构：
{
  "users": {
    "<uid>": {
      "name": "昵称",
      "total_score": 0, "games": 0, "wins": 0,
      "answered": 0, "correct": 0, "best_streak": 0,
      "score_by_bank": {"<bank_id>": 0},
      "best_by_bank": {"<bank_id>": 0},
      "games_by_bank": {"<bank_id>": 0},
      "last_played": "2026-12-21 17:00:00"
    }
  },
  "games": [ {最近若干局的摘要} ]
}
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Dict, List, Optional


def _new_user(name: str) -> dict:
    return {
        "name": name,
        "total_score": 0,
        "games": 0,
        "wins": 0,
        "answered": 0,
        "correct": 0,
        "best_streak": 0,
        "score_by_bank": {},
        "best_by_bank": {},
        "games_by_bank": {},
        "last_played": "",
    }


class ScoreStore:
    def __init__(self, path, keep_games: int = 100):
        self.path = Path(path)
        self.keep_games = max(0, int(keep_games))
        self.data = {"users": {}, "games": [], "bank_names": {}}
        self.load()

    # ------------------------------------------------------------------ 读写
    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                users = raw.get("users")
                games = raw.get("games")
                names = raw.get("bank_names")
                self.data["users"] = users if isinstance(users, dict) else {}
                self.data["games"] = games if isinstance(games, list) else []
                self.data["bank_names"] = names if isinstance(names, dict) else {}
        except Exception:
            # 存档损坏时保留原文件，另起一份空存档，避免直接覆盖掉用户数据
            try:
                self.path.rename(self.path.with_suffix(".corrupt.json"))
            except Exception:
                pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)  # 原子替换，写到一半崩了也不会损坏存档
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    # ------------------------------------------------------------------ 查询
    def bank_name(self, bank_id: str) -> str:
        return (self.data.get("bank_names") or {}).get(bank_id) or bank_id

    def get_user(self, uid: str) -> Optional[dict]:
        return self.data["users"].get(str(uid))

    def format_user(self, uid: str, fallback_name: str = "") -> str:
        u = self.get_user(uid)
        if not u:
            return f"{fallback_name or uid} 还没有任何战绩，先打一局吧。"
        acc = (u["correct"] / u["answered"] * 100) if u["answered"] else 0.0
        lines = [
            f"📊 {u.get('name') or uid} 的历史战绩",
            f"累计总分：{u['total_score']}",
            f"参赛局数：{u['games']}　夺冠：{u['wins']}",
            f"答题数：{u['answered']}　答对：{u['correct']}　正确率：{acc:.1f}%",
            f"最高连对：{u['best_streak']}",
        ]
        best = u.get("best_by_bank") or {}
        if best:
            lines.append("各题库最高分：")
            for bank_id, score in sorted(best.items(), key=lambda kv: -kv[1]):
                lines.append(f"  · {self.bank_name(bank_id)}：{score}")
        if u.get("last_played"):
            lines.append(f"最近参赛：{u['last_played']}")
        return "\n".join(lines)

    def ranking(self, bank_id: Optional[str] = None, top: int = 10) -> str:
        users = self.data["users"]
        if not users:
            return "还没有任何战绩。"

        rows = []
        for uid, u in users.items():
            if bank_id:
                score = (u.get("score_by_bank") or {}).get(bank_id, 0)
            else:
                score = u.get("total_score", 0)
            if score <= 0:
                continue
            rows.append((score, u.get("name") or uid, u.get("games", 0)))
        if not rows:
            return "该题库下还没有人有分数。"

        rows.sort(key=lambda r: -r[0])
        medals = ["🥇", "🥈", "🥉"]
        title = f"🏆 排行榜 · {self.bank_name(bank_id)}" if bank_id else "🏆 总分排行榜"
        lines = [title]
        for i, (score, name, games) in enumerate(rows[:top]):
            prefix = medals[i] if i < len(medals) else f"{i + 1}."
            lines.append(f"{prefix} {name}　{score} 分（{games} 局）")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 写入
    def record_game(
        self,
        group_id: str,
        bank_id: str,
        bank_name: str,
        total: int,
        players: List[dict],
        per_question: List[dict],
        finished_at: str,
    ) -> None:
        """players: [{uid, name, score, correct, answered, best_streak, time, win}]"""
        users = self.data["users"]
        self.data.setdefault("bank_names", {})[bank_id] = bank_name
        for p in players:
            uid = str(p["uid"])
            u = users.get(uid) or _new_user(p.get("name", uid))
            u["name"] = p.get("name") or u.get("name") or uid
            u["total_score"] += int(p["score"])
            u["games"] += 1
            u["wins"] += 1 if p.get("win") else 0
            u["answered"] += int(p["answered"])
            u["correct"] += int(p["correct"])
            u["best_streak"] = max(int(u.get("best_streak", 0)), int(p.get("best_streak", 0)))
            u["score_by_bank"][bank_id] = u["score_by_bank"].get(bank_id, 0) + int(p["score"])
            u["best_by_bank"][bank_id] = max(u["best_by_bank"].get(bank_id, 0), int(p["score"]))
            u["games_by_bank"][bank_id] = u["games_by_bank"].get(bank_id, 0) + 1
            u["last_played"] = finished_at
            users[uid] = u

        self.data["games"].append(
            {
                "group_id": str(group_id),
                "bank_id": bank_id,
                "bank_name": bank_name,
                "total": total,
                "finished_at": finished_at,
                "players": [
                    {
                        "uid": str(p["uid"]),
                        "name": p.get("name"),
                        "score": int(p["score"]),
                        "correct": int(p["correct"]),
                    }
                    for p in players
                ],
                "per_question": per_question,
            }
        )
        if self.keep_games:
            self.data["games"] = self.data["games"][-self.keep_games :]
        else:
            self.data["games"] = []
        self.save()
