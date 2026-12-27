"""单元测试：验证断网 30 分钟防失温自动回退逻辑与 Web 管理密码校验。"""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from app.boiler_client import BoilerState
from app.config import ConfigStore
from app.controller import HeatingController
from app.mijia_client import ThermostatState
from app.web import verify_control_pin


class FakeMijiaClient:
    def __init__(self) -> None:
        self.should_fail = False
        self.states: list[ThermostatState] = []

    def fetch_states(self) -> list[ThermostatState]:
        if self.should_fail:
            raise RuntimeError("Network unreachable")
        return list(self.states)


class FakeBoilerClient:
    def __init__(self, winter: bool = False, target: float = 42.0) -> None:
        self.device_id = 10000
        self.winter_mode = winter
        self.target_temp = target
        self.commands: list[tuple[str, object]] = []

    def token_info(self) -> dict:
        return {"mode": "mqtt_relay", "relay_connected": True, "upstream_connected": False}

    def fetch_state(self, trigger_select: bool = True) -> BoilerState:
        return BoilerState(
            device_id=self.device_id,
            online=True,
            power_on=True,
            winter_mode=self.winter_mode,
            heating_active=self.winter_mode,
            burning=False,
            dhw_active=False,
            water_temp=35.0,
            target_temp=self.target_temp,
        )

    def set_winter_mode(self, winter: bool) -> bool:
        self.winter_mode = winter
        self.commands.append(("winter", winter))
        return True

    def set_heating_temperature(self, temp: int) -> bool:
        self.target_temp = float(temp)
        self.commands.append(("temp", temp))
        return True


class TestOfflineFallbackAndPin(unittest.TestCase):
    def _make_controller(self, tmpdir: str, winter: bool = False):
        cfg_path = Path(tmpdir) / "config.json"
        state_path = Path(tmpdir) / "runtime_state.json"
        store = ConfigStore(cfg_path)
        store.update(
            {
                "dry_run": False,
                "auto_control_enabled": True,
                "offline_fallback_delay_sec": 1800,
                "heating_season_window_sec": 86400,
                "offline_fallback_temp": 45,
            }
        )
        mijia = FakeMijiaClient()
        boiler = FakeBoilerClient(winter=winter, target=42.0)
        ctrl = HeatingController(store, mijia, boiler, state_path=state_path)
        return ctrl, mijia, boiler, state_path

    def test_offline_over_30min_in_heating_season_switches_to_winter_45c(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctrl, mijia, boiler, _ = self._make_controller(td, winter=False)
            now = time.time()
            # 模拟 2 小时前有开过阀（属于取暖季）
            ctrl._last_valve_open_at = now - 7200
            mijia.should_fail = True

            # 1) 刚断网 -> 进入倒计时等待，不立即切冬季
            snap1 = ctrl.run_once()
            self.assertEqual(snap1["decision"]["action"], "OFFLINE_WAIT_FALLBACK")
            self.assertEqual(boiler.commands, [])

            # 2) 模拟已断网 31 分钟 -> 自动切冬季 + 设 45℃
            ctrl._mijia_down_since = now - 1860
            snap2 = ctrl.run_once()
            self.assertEqual(snap2["decision"]["action"], "OFFLINE_FALLBACK_WINTER")
            self.assertTrue(snap2["decision"]["executed"])
            self.assertEqual(boiler.commands, [("winter", True), ("temp", 45)])
            self.assertTrue(boiler.winter_mode)
            self.assertEqual(boiler.target_temp, 45.0)

            # 3) 再次轮询（仍断网，但壁挂炉已在冬季）-> HOLD，不重复下发指令
            snap3 = ctrl.run_once()
            self.assertEqual(snap3["decision"]["action"], "HOLD")
            self.assertEqual(len(boiler.commands), 2)

    def test_offline_in_summer_off_season_does_not_turn_on_heating(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctrl, mijia, boiler, _ = self._make_controller(td, winter=False)
            now = time.time()
            # 上次开阀在 3 天前（非取暖季）
            ctrl._last_valve_open_at = now - 3 * 86400
            ctrl._mijia_down_since = now - 3600
            mijia.should_fail = True

            snap = ctrl.run_once()
            self.assertEqual(snap["decision"]["action"], "HOLD")
            self.assertEqual(boiler.commands, [])
            self.assertFalse(boiler.winter_mode)

    def test_bootstrap_last_valve_open_from_recent_valve_updated_at(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctrl, mijia, _boiler, state_path = self._make_controller(td, winter=False)
            now = int(time.time())
            # 当前 6 屋全关阀，但某屋 1 小时前刚关阀 -> 证明 24h 内开过阀
            mijia.states = [
                ThermostatState(
                    did="1",
                    room="客厅",
                    name="地暖温控器",
                    model="scdvb.airrtc.sc8601",
                    online=True,
                    power_on=True,
                    current_temp=22.0,
                    target_temp=22.0,
                    valve_open=False,
                    valve_updated_at=now - 3600,
                )
            ]
            ctrl.run_once()
            self.assertGreater(ctrl._last_valve_open_at, 0)
            self.assertTrue(state_path.exists())

    def test_pin_verification(self) -> None:
        self.assertTrue(verify_control_pin("123456"))
        self.assertTrue(verify_control_pin(" 123456 "))
        self.assertFalse(verify_control_pin(""))
        self.assertFalse(verify_control_pin(None))
        self.assertFalse(verify_control_pin("999999"))
        self.assertFalse(verify_control_pin("1234560"))


if __name__ == "__main__":
    unittest.main()
