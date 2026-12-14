"""
飞书推送 - 发送复盘报告到飞书
复用 live_trader 的飞书凭据和消息通道
"""
import json
import os
import requests
from typing import Dict, Any, Optional


class FeishuSender:
    """飞书消息推送"""

    # 与 live_trader 保持一致的 .env 路径
    ENV_FILE_PATH = 'D:/.env'

    def __init__(self, settings: Dict = None, base_dir: str = None):
        self.settings = settings or {}
        self.feishu_cfg = self.settings.get('feishu', {})
        self.enabled = self.feishu_cfg.get('enabled', False)
        self.open_id = self.feishu_cfg.get('open_id', '')
        self.base_dir = base_dir or os.path.join(os.path.dirname(__file__), '..', '..')
        self.env_path = self.ENV_FILE_PATH

    def send_report(self, card: Dict, markdown: str,
                    report_path: Optional[str] = None) -> bool:
        """发送复盘报告到飞书"""
        if not self.enabled:
            print("[FEISHU] 飞书未启用")
            return False

        # 保存完整报告到文件
        if report_path:
            try:
                os.makedirs(os.path.dirname(report_path), exist_ok=True)
                with open(report_path, 'w', encoding='utf-8') as f:
                    f.write(markdown)
            except Exception as e:
                print(f"[FEISHU] 保存报告失败: {e}")

        # 构建消息文本
        msg_text = self._build_message_text(card, report_path)
        title = card.get('title', 'QQQ 复盘日报')

        # 发送飞书卡片消息
        return self._send_card(title, msg_text)

    def build_feishu_message(self, card: Dict, markdown: str,
                              report_path: Optional[str] = None) -> Dict:
        """构建飞书消息体（兼容接口）"""
        summary_lines = []
        for section in card.get('sections', []):
            summary_lines.append(f"**{section.get('title', '')}**")
            if 'fields' in section:
                for field in section['fields']:
                    summary_lines.append(f"• {field['name']}: {field['value']}")
            if 'content' in section:
                summary_lines.append(section['content'])
            summary_lines.append('')

        if report_path:
            summary_lines.append(f'📄 完整报告: {report_path}')

        return {
            'title': card.get('title', 'QQQ 复盘日报'),
            'content': '\n'.join(summary_lines),
            'report_path': report_path,
        }

    def _build_message_text(self, card: Dict, report_path: Optional[str] = None) -> str:
        """构建纯文本消息"""
        lines = []
        for section in card.get('sections', []):
            lines.append(f"【{section.get('title', '')}】")
            if 'fields' in section:
                for field in section['fields']:
                    lines.append(f"  {field['name']}: {field['value']}")
            if 'content' in section:
                lines.append(section['content'])
            lines.append('')

        if report_path:
            lines.append(f'📄 完整报告: {report_path}')

        return '\n'.join(lines)

    def _get_token(self) -> Optional[str]:
        """获取飞书 tenant_access_token"""
        app_id = app_secret = None
        env_path = self.env_path
        if os.path.exists(env_path):
            for line in open(env_path, encoding='utf-8'):
                if line.strip().startswith('FEISHU_APP_ID'):
                    app_id = line.split('=', 1)[1].strip()
                elif line.strip().startswith('FEISHU_APP_SECRET'):
                    app_secret = line.split('=', 1)[1].strip()

        if not app_id or not app_secret:
            print("[FEISHU] 凭据未配置")
            return None

        try:
            resp = requests.post(
                'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
                json={'app_id': app_id, 'app_secret': app_secret},
                timeout=10
            )
            data = resp.json()
            if data.get('code') == 0:
                return data['tenant_access_token']
            print(f"[FEISHU] token获取失败: {data}")
        except Exception as e:
            print(f"[FEISHU] token请求异常: {e}")
        return None

    def _send_card(self, title: str, content: str) -> bool:
        """发送飞书卡片消息"""
        token = self._get_token()
        if not token:
            return False

        open_id = self.open_id
        if not open_id:
            print("[FEISHU] 未配置 open_id")
            return False

        # 构建富文本卡片
        card_content = {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": "blue"
            },
            "elements": [
                {
                    "tag": "markdown",
                    "content": content
                }
            ]
        }

        payload = {
            'receive_id': open_id,
            'msg_type': 'interactive',
            'content': json.dumps(card_content, ensure_ascii=False)
        }

        try:
            resp = requests.post(
                'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                json=payload,
                timeout=15
            )
            result = resp.json()
            if result.get('code') == 0:
                print("[FEISHU] 复盘报告推送成功")
                return True
            print(f"[FEISHU] 推送失败: {result}")
        except Exception as e:
            print(f"[FEISHU] 推送异常: {e}")
        return False

    def send_text(self, text: str) -> bool:
        """发送纯文本消息"""
        token = self._get_token()
        if not token or not self.open_id:
            return False

        payload = {
            'receive_id': self.open_id,
            'msg_type': 'text',
            'content': json.dumps({'text': f"[QQQ复盘]\n{text}"}, ensure_ascii=False)
        }

        try:
            resp = requests.post(
                'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                json=payload,
                timeout=10
            )
            return resp.json().get('code') == 0
        except Exception:
            return False

    def send_card_payload(self, card_payload: dict) -> bool:
        """发送预构建的飞书 interactive card（直接使用 CardReporter 生成的卡片）

        Args:
            card_payload: {"msg_type": "interactive", "content": json_string}

        Returns:
            bool: 是否发送成功
        """
        token = self._get_token()
        if not token or not self.open_id:
            print("[FEISHU] 凭据或 open_id 未配置")
            return False

        payload = {
            'receive_id': self.open_id,
            'msg_type': card_payload.get('msg_type', 'interactive'),
            'content': card_payload.get('content', '{}'),
        }

        try:
            resp = requests.post(
                'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                json=payload,
                timeout=15
            )
            result = resp.json()
            if result.get('code') == 0:
                print("[FEISHU] 卡片消息推送成功")
                return True
            print(f"[FEISHU] 推送失败: {result}")
            return False
        except Exception as e:
            print(f"[FEISHU] 推送异常: {e}")
            return False
