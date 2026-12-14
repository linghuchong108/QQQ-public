# -*- coding: utf-8 -*-
"""历史快照加载器：合并本模块缓存 + 旧版 option_chain_analytics 缓存，按日期去重排序。

用途：
- P1.4 IV Rank（历史 ATM IV 序列）
- P1.5 Flow（前一交易日 OI / IV 对比）
- P1.11 反馈数据库（预测 vs 实际）
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Iterator, List, Optional

from .config import WORKSPACE

LEGACY_CACHE_DIRS = [
    os.path.join(WORKSPACE, "data", "nvda_intraday", "cache"),          # 本模块
    os.path.join(WORKSPACE, "option_chain_analytics", "cache"),        # 旧版
]


def _parse_date(name: str) -> Optional[str]:
    """从文件名 NVDA_YYYYMMDD.json 提取 YYYYMMDD。"""
    base = os.path.basename(name)
    if not base.startswith("NVDA_") or not base.endswith(".json"):
        return None
    d = base[len("NVDA_"):-len(".json")]
    return d if len(d) == 8 and d.isdigit() else None


def load_snapshot(path: str) -> Optional[Dict[str, Any]]:
    """读取快照文件，兼容本模块与旧版两种格式。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or "contracts" not in d:
            return None
        # 旧版: spot_price；本模块: spot.last
        if "spot" in d and isinstance(d.get("spot"), dict):
            d["spot_price"] = d["spot"]["last"]
        return d
    except Exception:
        return None


def iter_daily_snapshots(cache_dirs: Optional[List[str]] = None) -> Iterator[tuple]:
    """迭代 (YYYYMMDD, snapshot)，跨目录去重，日期升序。"""
    dirs = cache_dirs or LEGACY_CACHE_DIRS
    seen: Dict[str, str] = {}
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if not f.startswith("NVDA_") or not f.endswith(".json"):
                continue
            path = os.path.join(d, f)
            ds = _parse_date(f)
            if ds is None:
                continue
            if ds in seen:  # 本模块缓存优先，旧版不覆盖
                continue
            snap = load_snapshot(path)
            if snap is not None:
                seen[ds] = path
    for ds in sorted(seen):
        yield ds, load_snapshot(seen[ds])


def load_history(cache_dirs: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """全部历史快照列表（日期升序）。"""
    return [{"date": ds, "snapshot": snap} for ds, snap in iter_daily_snapshots(cache_dirs)]
