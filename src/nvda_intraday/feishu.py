# -*- coding: utf-8 -*-
"""飞书推送（自包含实现，与 option_chain_analytics 解耦）"""
from __future__ import annotations

import json
import os
from typing import Optional

import requests

from .config import WORKSPACE


def _load_env() -> dict:
    env = {}
    path = os.path.join(WORKSPACE, ".env")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _get_token(app_id: str, app_secret: str) -> str:
    resp = requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": app_id, "app_secret": app_secret},
        timeout=10,
    )
    return resp.json().get("tenant_access_token", "")


def send_card(open_id: str, card: dict) -> bool:
    """发送 interactive 卡片消息。"""
    env = _load_env()
    app_id, app_secret = env.get("FEISHU_APP_ID", ""), env.get("FEISHU_APP_SECRET", "")
    if not app_id or not app_secret:
        print("⚠️ 飞书凭证未配置", flush=True)
        return False
    try:
        token = _get_token(app_id, app_secret)
        if not token:
            print("⚠️ 飞书 token 获取失败", flush=True)
            return False
        resp = requests.post(
            "https://open.feishu.cn/open-apis/im/v1/messages",
            params={"receive_id_type": "open_id"},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"receive_id": open_id, "msg_type": "interactive",
                  "content": json.dumps(card, ensure_ascii=False)},
            timeout=15,
        )
        result = resp.json()
        if result.get("code") == 0:
            print("✅ 飞书卡片已发送", flush=True)
            return True
        print(f"⚠️ 飞书返回错误: {result}", flush=True)
        return False
    except Exception as e:
        print(f"⚠️ 飞书发送失败: {e}", flush=True)
        return False
