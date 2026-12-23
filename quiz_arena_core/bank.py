"""题库管理：扫描、校验、解析、抽题。

题库文件格式（data/banks/*.json）：

{
  "id": "bank_id",
  "name": "题库显示名",
  "description": "可选",
  "source": "可选，来源与许可",
  "questions": [
    {
      "id": "q001",
      "question": "题干",
      "options": ["A内容", "B内容", "C内容", "D内容"],
      "answer": 0,            // 索引，或字母 "A"/"B"...
      "explanation": "可选解析",
      "difficulty": 2,        // 可选 1-4
      "tags": ["可选"]
    }
  ]
}

非法题目会被跳过并记录在 self.errors 里，不会让整个题库加载失败。
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from .models import Question

LETTERS = "ABCDEFGH"


@dataclass
class Bank:
    id: str
    name: str
    description: str
    source: str
    path: str
    questions: List[Question] = field(default_factory=list)


class BankManager:
    def __init__(self, dirs):
        self.dirs = [Path(d) for d in dirs]
        self.banks: dict = {}
        self.errors: List[str] = []
        self.reload()

    # ------------------------------------------------------------------ 加载
    def reload(self) -> None:
        self.banks.clear()
        self.errors.clear()
        for d in self.dirs:
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*.json")):
                if f.name.startswith("_"):
                    continue  # _template.json 之类的模板/说明文件不当作题库加载
                try:
                    bank = self._load_file(f)
                except Exception as e:  # 单个文件坏掉不影响其它题库
                    self.errors.append(f"{f.name}: {e}")
                    continue
                if bank is None:
                    continue
                if not bank.questions:
                    self.errors.append(f"{f.name}: 没有一道合法题目")
                    continue
                if bank.id in self.banks:
                    self.errors.append(f"{f.name}: 题库 id「{bank.id}」重复，已跳过")
                    continue
                self.banks[bank.id] = bank

    def _load_file(self, path: Path) -> Optional[Bank]:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("顶层必须是 JSON 对象")
        bank_id = str(data.get("id") or path.stem).strip()
        name = str(data.get("name") or bank_id).strip()
        raw_questions = data.get("questions")
        if not isinstance(raw_questions, list):
            raise ValueError("缺少 questions 数组")

        questions: List[Question] = []
        for i, raw in enumerate(raw_questions):
            q = self._parse_question(raw, f"{bank_id}_{i + 1:04d}")
            if q is not None:
                questions.append(q)

        return Bank(
            id=bank_id,
            name=name,
            description=str(data.get("description") or "").strip(),
            source=str(data.get("source") or "").strip(),
            path=str(path),
            questions=questions,
        )

    def _parse_question(self, raw, fallback_id: str) -> Optional[Question]:
        if not isinstance(raw, dict):
            return None
        stem = str(raw.get("question") or "").strip()
        options = [str(o).strip() for o in (raw.get("options") or []) if str(o).strip()]
        if not stem or len(options) < 2:
            return None
        if len(set(options)) != len(options):  # 选项重复会让玩家无法作答
            return None

        answer = raw.get("answer")
        if isinstance(answer, str):
            key = answer.strip().upper()
            if key in LETTERS:
                answer = LETTERS.index(key)
            else:
                return None
        if not isinstance(answer, int) or isinstance(answer, bool):
            return None
        if not 0 <= answer < len(options):
            return None

        try:
            difficulty = int(raw.get("difficulty", 2))
        except (TypeError, ValueError):
            difficulty = 2

        tags = raw.get("tags")
        if not isinstance(tags, list):
            tags = []

        return Question(
            qid=str(raw.get("id") or fallback_id).strip(),
            question=stem,
            options=options,
            answer=answer,
            explanation=str(raw.get("explanation") or "").strip(),
            difficulty=max(1, min(4, difficulty)),
            tags=[str(t) for t in tags],
            src=str(raw.get("src") or "").strip(),
            source_url=str(raw.get("source_url") or "").strip(),
            verified=bool(raw.get("verified", True)),
        )

    # ------------------------------------------------------------------ 查询
    def list_banks(self) -> List[Bank]:
        return list(self.banks.values())

    def first(self) -> Optional[Bank]:
        for b in self.banks.values():
            return b
        return None

    def get(self, bank_id: str) -> Optional[Bank]:
        return self.banks.get(bank_id)

    def resolve(self, key) -> Optional[Bank]:
        """按 id / 名称 / 序号（1 起）/ 名称子串 解析题库。"""
        if key is None:
            return None
        key = str(key).strip()
        if not key:
            return None

        banks = self.list_banks()
        if key.isdigit():
            idx = int(key) - 1
            if 0 <= idx < len(banks):
                return banks[idx]
            return None

        low = key.lower()
        for b in banks:
            if b.id.lower() == low or b.name.lower() == low:
                return b
        for b in banks:
            if low in b.id.lower() or low in b.name.lower():
                return b
        return None

    # ------------------------------------------------------------------ 抽题
    def draw(self, bank_id: str, count: int) -> List[Question]:
        """随机抽 count 道不重复的题；题库不够时打乱后循环补齐。"""
        bank = self.banks.get(bank_id)
        if bank is None or not bank.questions or count <= 0:
            return []
        pool = list(bank.questions)
        if count <= len(pool):
            return random.sample(pool, count)
        out: List[Question] = []
        while len(out) < count:
            random.shuffle(pool)
            out.extend(pool)
        return out[:count]
