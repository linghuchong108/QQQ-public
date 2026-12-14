#!/usr/bin/env python3
"""
V10.6 Hotfix Patcher - Apply 5 patches to live_trader.py
"""
import sys

FILE = r"D:\qqq-trading-system-main\live_trader.py"

with open(FILE, 'r', encoding='utf-8') as f:
    src = f.read()

# ==============================================
# Patch 1: watchdog heartbeat in _process_pending_orders
# ==============================================
old1 = '''    def _process_pending_orders(self):
        """\u5728\u6bcf5\u79d2\u4e3b\u5faa\u73af\u4e2d\u8c03\u7528\uff0c\u5904\u7406\u6240\u6709\u5f02\u6b65\u8ba2\u5355\u72b6\u6001\uff08\u975e\u963b\u585e\uff09"""
        if not self._pending_orders:
            return

        now = time.time()
        completed_ids = []

        for order_id, pending in list(self._pending_orders.items()):'''

new1 = '''    def _process_pending_orders(self):
        """\u5728\u6bcf5\u79d2\u4e3b\u5faa\u73af\u4e2d\u8c03\u7528\uff0c\u5904\u7406\u6240\u6709\u5f02\u6b65\u8ba2\u5355\u72b6\u6001\uff08\u975e\u963b\u585e\uff09"""
        if not self._pending_orders:
            return

        now = time.time()
        completed_ids = []

        for order_id, pending in list(self._pending_orders.items()):
            # [V10.6 Hotfix] update heartbeat per order to prevent watchdog false-kill
            self._update_heartbeat()'''

assert old1 in src, "Patch 1 FAIL"
src = src.replace(old1, new1, 1)
print("Patch 1 OK")

# ==============================================
# Patch 2: overnight put ban
# ==============================================
# 2a: _is_overnight_session method
old2a = '''    def _is_early_session(self):
        """\u5f00\u76d8\u540e45\u5206\u949f\u5185\uff0809:30-10:15 ET\uff09\uff0c\u907f\u514d\u65e9\u76d8\u5267\u70c8\u6ce2\u52a8\u8bef\u5224\u7ed3\u6784"""
        from zoneinfo import ZoneInfo
        _et = datetime.now(ZoneInfo("America/New_York"))
        _et_min = _et.hour * 60 + _et.minute
        session_start = 9 * 60 + 30  # 09:30 ET
        return 0 <= (_et_min - session_start) < 45'''

new2a = '''    def _is_early_session(self):
        """\u5f00\u76d8\u540e45\u5206\u949f\u5185\uff0809:30-10:15 ET\uff09\uff0c\u907f\u514d\u65e9\u76d8\u5267\u70c8\u6ce2\u52a8\u8bef\u5224\u7ed3\u6784"""
        from zoneinfo import ZoneInfo
        _et = datetime.now(ZoneInfo("America/New_York"))
        _et_min = _et.hour * 60 + _et.minute
        session_start = 9 * 60 + 30  # 09:30 ET
        return 0 <= (_et_min - session_start) < 45

    # ===== [V10.6 PATCH] overnight session detection =====
    def _is_overnight_session(self):
        """Check if currently outside US regular trading hours (09:30-16:00 ET).
        Returns True if overnight session (put trading banned).
        """
        from zoneinfo import ZoneInfo
        _et = datetime.now(ZoneInfo("America/New_York"))
        _et_min = _et.hour * 60 + _et.minute
        return _et_min < 9 * 60 + 30 or _et_min > 16 * 60'''

assert old2a in src, "Patch 2a FAIL"
src = src.replace(old2a, new2a, 1)
print("Patch 2a OK")

# 2b: overnight put block in _apply_trend_bias_filter
old2b = '''    def _apply_trend_bias_filter(self, direction, signal_score):
        """
        \u65b9\u5411\u504f\u89c1\u81ea\u9002\u5e94\u8fc7\u6ee4\u5668\uff08V10.1 - \u5f7b\u5e95\u5e9f\u9664\u786c\u914d\u989d\uff09
        \u539f\u5219\uff1a\u8d8b\u52bf\u5e02\u7528\u7ed3\u6784/\u8870\u7aed\u505a\u9006\u52bf\uff0c\u9707\u8361\u5e02\u7eaf\u770b\u8bc4\u5206\uff0c\u7edd\u4e0d\u5f3a\u5236\u914d\u6bd4

        \u53c2\u6570:
            direction: 'call' \u6216 'put'
            signal_score: \u5f53\u524d\u4fe1\u53f7\u7684\u8bc4\u5206 (0-100)

        \u8fd4\u56de:
            int: \u4fee\u6539\u540e\u7684\u4fe1\u53f7\u8bc4\u5206\uff0c0\u8868\u793a\u62d2\u7edd\u6b64\u4fe1\u53f7
        """
        # \u83b7\u53d6\u5e02\u573a\u72b6\u6001
        regime_params = self.engine.get_regime_params()
        regime = regime_params['regime']
        wss_val = self.wss if self.wss is not None else 0.0'''

new2b = '''    def _apply_trend_bias_filter(self, direction, signal_score):
        """
        \u65b9\u5411\u504f\u89c1\u81ea\u9002\u5e94\u8fc7\u6ee4\u5668\uff08V10.1 - \u5f7b\u5e95\u5e9f\u9664\u786c\u914d\u989d\uff09
        \u539f\u5219\uff1a\u8d8b\u52bf\u5e02\u7528\u7ed3\u6784/\u8870\u7aed\u505a\u9006\u52bf\uff0c\u9707\u8361\u5e02\u7eaf\u770b\u8bc4\u5206\uff0c\u7edd\u4e0d\u5f3a\u5236\u914d\u6bd4

        \u53c2\u6570:
            direction: 'call' \u6216 'put'
            signal_score: \u5f53\u524d\u4fe1\u53f7\u7684\u8bc4\u5206 (0-100)

        \u8fd4\u56de:
            int: \u4fee\u6539\u540e\u7684\u4fe1\u53f7\u8bc4\u5206\uff0c0\u8868\u793a\u62d2\u7edd\u6b64\u4fe1\u53f7
        """
        # ===== [V10.6 PATCH] overnight put ban =====
        if direction == 'put' and self._is_overnight_session():
            # Overnight: low liquidity, unreliable structure. Block puts unless price >> VWAP (>0.3%)
            try:
                vwap_val = float(self.engine.get_vwap() or 0)
                current_price = self.current_price or 0
                if current_price > 0 and vwap_val > 0 and (current_price - vwap_val) / vwap_val > 0.003:
                    pass  # price well above VWAP, allow put
                else:
                    print("  [V10.6][X] Overnight ban: reject PUT (overnight, price=${:.2f}, vwap=${:.2f})".format(current_price, vwap_val))
                    self._add_event('OVERNIGHT_PUT_BLOCK dir=put', 'signal')
                    return 0
            except:
                print("  [V10.6][X] Overnight ban: reject PUT (VWAP/Price unavailable)")
                return 0

        # \u83b7\u53d6\u5e02\u573a\u72b6\u6001
        regime_params = self.engine.get_regime_params()
        regime = regime_params['regime']
        wss_val = self.wss if self.wss is not None else 0.0'''

assert old2b in src, "Patch 2b FAIL"
src = src.replace(old2b, new2b, 1)
print("Patch 2b OK")

# ==============================================
# Patch 3: 10-min market open warmup in _check_signal_20s
# ==============================================
old3 = '''        # [FAIL] \u4fe1\u53f7\u68c0\u6d4b\u5df2\u79fb\u81f3 _on_candlestick\uff08\u53ea\u7528\u771f\u5b9eK\u7ebf\uff0c\u907f\u514d\u5047K\u7ebf\u4f2a\u9020\u7a81\u7834\uff09
        # _check_breakout / _check_reversal / _check_reversal_enhanced \u4e0d\u5728\u6b64\u8c03\u7528

        # v6.4 \u524d\u7f6e\u5b9e\u65f6\u7a81\u7834\u4fe1\u53f7\u68c0\u6d4b\uff08\u57fa\u4e8etick\u4ef7\u683c\uff0c\u975e\u5047K\u7ebf\uff09'''

new3 = '''        # [FAIL] \u4fe1\u53f7\u68c0\u6d4b\u5df2\u79fb\u81f3 _on_candlestick\uff08\u53ea\u7528\u771f\u5b9eK\u7ebf\uff0c\u907f\u514d\u5047K\u7ebf\u4f2a\u9020\u7a81\u7834\uff09
        # _check_breakout / _check_reversal / _check_reversal_enhanced \u4e0d\u5728\u6b64\u8c03\u7528

        # ===== [V10.6 PATCH] 10-min market open cooldown (09:30-09:40 ET) =====
        # Volatile open period: block all entry signals
        _sess_start = 9 * 60 + 30
        if _sess_start <= cur_min_et < _sess_start + 10:
            self._update_heartbeat()
            return

        # v6.4 \u524d\u7f6e\u5b9e\u65f6\u7a81\u7834\u4fe1\u53f7\u68c0\u6d4b\uff08\u57fa\u4e8etick\u4ef7\u683c\uff0c\u975e\u5047K\u7ebf\uff09'''

assert old3 in src, "Patch 3 FAIL"
src = src.replace(old3, new3, 1)
print("Patch 3 OK")

# ==============================================
# Patch 4: death spiral lock
# ==============================================
# 4a: _check_death_spiral_lock method before _check_scale_in
old4a = '''    def _check_scale_in(self, current_price):
        """
        v6.4 \u5206\u6279\u52a0\u4ed3\u903b\u8f91\u3002
        \u5f00\u4ed3\u540e5\u5206\u949f\u5185\uff0c\u4ef7\u683c\u671d\u6709\u5229\u65b9\u5411\u8fd0\u884c\u8d85\u8fc7scale_in_threshold\uff0c
        \u4e14\u4fe1\u53f7\u6761\u4ef6\u4f9d\u7136\u6ee1\u8db3\uff0c\u518d\u8ffd\u52a0\u4ed3\u4f4d\u3002
        """'''

new4a = '''    # ===== [V10.6 PATCH] Death spiral fuse =====
    def _check_death_spiral_lock(self, direction):
        """Check if existing same-direction position is floating in loss.
        If so, block new entries to prevent averaging-down death spiral.
        Returns True=locked(block entry), False=allow.
        """
        if not self.position:
            return False
        pos_dir = self.position.get('dir', '')
        if pos_dir != direction:
            return False
        pnl_pct = self.position.get('pnl_pct', 0) or 0
        if pnl_pct < 0:
            print("  [V10.6][X] Death spiral lock: existing {} pos floating {:.1f}%, block new {} entry".format(pos_dir, pnl_pct * 100, direction))
            self._add_event('DEATH_SPIRAL_LOCK dir={} pnl={:.1f}%'.format(direction, pnl_pct * 100), 'error')
            return True
        return False

    def _check_scale_in(self, current_price):
        """
        v6.4 \u5206\u6279\u52a0\u4ed3\u903b\u8f91\u3002
        \u5f00\u4ed3\u540e5\u5206\u949f\u5185\uff0c\u4ef7\u683c\u671d\u6709\u5229\u65b9\u5411\u8fd0\u884c\u8d85\u8fc7scale_in_threshold\uff0c
        \u4e14\u4fe1\u53f7\u6761\u4ef6\u4f9d\u7136\u6ee1\u8db3\uff0c\u518d\u8ffd\u52a0\u4ed3\u4f4d\u3002
        """'''

assert old4a in src, "Patch 4a FAIL"
src = src.replace(old4a, new4a, 1)
print("Patch 4a OK")

# 4b: death spiral check in _check_scale_in
old4b = '''        pos = self.position
        if not pos or self.scale_in_done:
            return

        entry_time = pos.get('entry_time')'''

new4b = '''        pos = self.position
        if not pos or self.scale_in_done:
            return

        # [V10.6] death spiral lock: no scale-in when floating loss
        if self._check_death_spiral_lock(pos['dir']):
            return

        entry_time = pos.get('entry_time')'''

assert old4b in src, "Patch 4b FAIL"
src = src.replace(old4b, new4b, 1)
print("Patch 4b OK")

# 4c: death spiral check in _execute_trade_inner
old4c = '''        # ===== \u5f00\u4ed3\u524d\u68c0\u67e5\uff1a\u5df2\u6709\u6301\u4ed3\u7981\u6b62\u91cd\u590d\u5f00\u4ed3 =====
        try:
            existing = self._check_longbridge_position()
            if existing > 0:
                print(f"  [X] \u5df2\u6709\u6301\u4ed3 {existing}\u5f20\uff0c\u7981\u6b62\u91cd\u590d\u5f00\u4ed3")
                return
        except Exception as e:
            print(f"  [WARN][X] \u68c0\u67e5\u6301\u4ed3\u5931\u8d25: {e}\uff0c\u8df3\u8fc7\u672c\u6b21\u5f00\u4ed3")
            return'''

new4c = '''        # ===== [V10.6] death spiral fuse: block new same-direction entry when floating loss =====
        if self._check_death_spiral_lock(sig['dir']):
            return

        # ===== \u5f00\u4ed3\u524d\u68c0\u67e5\uff1a\u5df2\u6709\u6301\u4ed3\u7981\u6b62\u91cd\u590d\u5f00\u4ed3 =====
        try:
            existing = self._check_longbridge_position()
            if existing > 0:
                print(f"  [X] \u5df2\u6709\u6301\u4ed3 {existing}\u5f20\uff0c\u7981\u6b62\u91cd\u590d\u5f00\u4ed3")
                return
        except Exception as e:
            print(f"  [WARN][X] \u68c0\u67e5\u6301\u4ed3\u5931\u8d25: {e}\uff0c\u8df3\u8fc7\u672c\u6b21\u5f00\u4ed3")
            return'''

assert old4c in src, "Patch 4c FAIL"
src = src.replace(old4c, new4c, 1)
print("Patch 4c OK")

# ==============================================
# Patch 5: tighten strike zone OTM limit from 4.0 to 3.0
# ==============================================
old5 = '''            max_otm = 4.5 if _early_open else 4.0
            if not (0.5 <= otm_dist <= max_otm):
                self._add_event('REJECTED_STRIKE_ZONE strike=%.2f diff=%.2f' % (strike, otm_dist), 'error')
                print(f"  [V10.4][X] \u4ef7\u533a\u62d2\u7edd: PUT\u865a\u503c{otm_dist:.2f}\u4e0d\u5728[0.5, {max_otm}]\u533a\u95f4\uff0cstrike=${strike:.2f}")
                return False
        else:  # call
            # \u26a0\ufe0f FIX: CALL OTM(\u865a\u503c) = strike > current_price, CALL ITM(\u5b9e\u503c) = strike < current_price
            # \u65e7\u4ee3\u7801 otm_dist = current_price - strike \u5224\u5b9a\u53cd\u8f6c\uff0c\u5bfc\u81f4\u5408\u6cd5OTM\u88ab\u5f53ITM\u62d2\u7edd
            if strike < current_price:
                self._add_event('REJECTED_ITM_CALL strike=%.2f price=%.2f' % (strike, current_price), 'error')
                print(f"  [V10.4][X] \u4ef7\u533a\u62d2\u7edd: CALL\u5b9e\u503c strike=${strike:.2f} < price=${current_price:.2f}")
                return False
            otm_dist = strike - current_price  # FIX: \u6b63\u6570 = OTM\u8ddd\u79bb
            # \u65e9\u76d8\u653e\u5bbdCALL\u4e0a\u9650
            max_otm = 4.5 if _early_open else 4.0
            if not (0.5 <= otm_dist <= max_otm):
                self._add_event('REJECTED_STRIKE_ZONE strike=%.2f diff=%.2f' % (strike, otm_dist), 'error')
                print(f"  [V10.4][X] \u4ef7\u533a\u62d2\u7edd: CALL\u865a\u503c{otm_dist:.2f}\u4e0d\u5728[0.5, {max_otm}]\u533a\u95f4\uff0cstrike=${strike:.2f}")
                return False'''

new5 = '''            # [V10.6] tighten PUT OTM limit to 3.0 (was 4.5 early / 4.0 normal - too loose)
            max_otm = 3.5 if _early_open else 3.0
            if not (0.5 <= otm_dist <= max_otm):
                self._add_event('REJECTED_STRIKE_ZONE strike=%.2f diff=%.2f' % (strike, otm_dist), 'error')
                print(f"  [V10.6][X] Strike zone reject: PUT OTM {otm_dist:.2f} not in [0.5, {max_otm}], strike=${strike:.2f}")
                return False
        else:  # call
            if strike < current_price:
                self._add_event('REJECTED_ITM_CALL strike=%.2f price=%.2f' % (strike, current_price), 'error')
                print(f"  [V10.6][X] Strike zone reject: CALL ITM strike=${strike:.2f} < price=${current_price:.2f}")
                return False
            otm_dist = strike - current_price
            # [V10.6] tighten CALL OTM limit to 3.0 (was 4.5 early / 4.0 normal - too loose)
            max_otm = 3.5 if _early_open else 3.0
            if not (0.5 <= otm_dist <= max_otm):
                self._add_event('REJECTED_STRIKE_ZONE strike=%.2f diff=%.2f' % (strike, otm_dist), 'error')
                print(f"  [V10.6][X] Strike zone reject: CALL OTM {otm_dist:.2f} not in [0.5, {max_otm}], strike=${strike:.2f}")
                return False'''

assert old5 in src, "Patch 5 FAIL"
src = src.replace(old5, new5, 1)
print("Patch 5 OK")

# ====== Write ======
with open(FILE, 'w', encoding='utf-8') as f:
    f.write(src)

print("\n=== V10.6 all 5 patches applied successfully ===")
print("  1. watchdog heartbeat - _process_pending_orders")
print("  2. overnight put ban - _is_overnight_session + _apply_trend_bias_filter")
print("  3. 10-min open cooldown - _check_signal_20s")
print("  4. death spiral lock - _check_death_spiral_lock")
print("  5. strike zone tighten - _validate_strike_zone OTM limit 3.0")
