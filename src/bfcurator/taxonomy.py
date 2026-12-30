# -*- coding: utf-8 -*-
"""标签词表：加载、校验、查询。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from . import config


@dataclass
class TagGroup:
    key: str
    name: str
    description: str = ""
    terms: list[str] = field(default_factory=list)


@dataclass
class Taxonomy:
    version: int
    name: str
    description: str
    groups: list[TagGroup]
    path: str = ""

    @property
    def terms(self) -> set[str]:
        out: set[str] = set()
        for g in self.groups:
            out.update(g.terms)
        return out

    def group_of(self, term: str) -> Optional[str]:
        for g in self.groups:
            if term in g.terms:
                return g.name
        return None

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "name": self.name,
            "description": self.description,
            "path": self.path,
            "groups": [
                {"key": g.key, "name": g.name, "description": g.description, "terms": list(g.terms)}
                for g in self.groups
            ],
        }

    def validate(self) -> list[str]:
        problems: list[str] = []
        seen: dict[str, str] = {}
        for g in self.groups:
            for t in g.terms:
                if not str(t).strip():
                    problems.append(f"{g.name}: 存在空词条")
                    continue
                if t in seen:
                    problems.append(f"词条重复: {t}（{seen[t]} / {g.name}）")
                seen[t] = g.name
        if not self.groups:
            problems.append("词表为空")
        return problems


def load_taxonomy(path: str | Path | None = None) -> Taxonomy:
    p = Path(path).expanduser() if path else config.ensure_taxonomy_file()
    if not p.is_file():
        raise FileNotFoundError(f"找不到词表文件: {p}")
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    groups: list[TagGroup] = []
    for g in data.get("groups") or []:
        if not isinstance(g, dict):
            continue
        groups.append(
            TagGroup(
                key=str(g.get("key") or ""),
                name=str(g.get("name") or g.get("key") or ""),
                description=str(g.get("description") or ""),
                terms=[str(t).strip() for t in (g.get("terms") or []) if str(t).strip()],
            )
        )
    return Taxonomy(
        version=int(data.get("version") or 1),
        name=str(data.get("name") or "素材标签词表"),
        description=str(data.get("description") or ""),
        groups=groups,
        path=str(p),
    )
