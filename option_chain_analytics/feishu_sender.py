#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞书消息发送器 - 支持卡片消息和纯文本
"""
from __future__ import annotations

import json
import os
import requests
from typing import Optional


def _get_env():
    """读取飞书环境变量"""
    env = {}
    env_path = "D:/.env"
    if os.path.exists(env_path):
        with open(env_path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and '=' in line and not line.startswith('#'):
                    k, v = line.split('=', 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _get_token(app_id: str, app_secret: str) -> str:
    """获取飞书 tenant_access_token"""
    resp = requests.post(
        'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
        json={'app_id': app_id, 'app_secret': app_secret},
        timeout=10,
    )
    return resp.json().get('tenant_access_token', '')


def send_text(open_id: str, content: str) -> bool:
    """发送纯文本消息"""
    env = _get_env()
    app_id = env.get('FEISHU_APP_ID', '')
    app_secret = env.get('FEISHU_APP_SECRET', '')
    if not app_id or not app_secret:
        print(" 飞书凭证未配置")
        return False

    try:
        token = _get_token(app_id, app_secret)
        if not token:
            return False
        resp = requests.post(
            'https://open.feishu.cn/open-apis/im/v1/messages',
            params={'receive_id_type': 'open_id'},
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
            json={
                'receive_id': open_id,
                'msg_type': 'text',
                'content': json.dumps({'text': content}),
            },
            timeout=10,
        )
        result = resp.json()
        return result.get('code') == 0
    except Exception as e:
        print(f" 飞书发送失败: {e}")
        return False


def send_card(open_id: str, card: dict) -> bool:
    """发送卡片消息（interactive类型）"""
    env = _get_env()
    app_id = env.get('FEISHU_APP_ID', '')
    app_secret = env.get('FEISHU_APP_SECRET', '')
    if not app_id or not app_secret:
        print(" 飞书凭证未配置")
        return False

    try:
        token = _get_token(app_id, app_secret)
        if not token:
            return False
        resp = requests.post(
            'https://open.feishu.cn/open-apis/im/v1/messages',
            params={'receive_id_type': 'open_id'},
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
            json={
                'receive_id': open_id,
                'msg_type': 'interactive',
                'content': json.dumps(card),
            },
            timeout=15,
        )
        result = resp.json()
        if result.get('code') == 0:
            print(" 飞书卡片消息已发送")
            return True
        else:
            print(f" 飞书返回错误: {result}")
            return False
    except Exception as e:
        print(f" 飞书发送失败: {e}")
        return False
