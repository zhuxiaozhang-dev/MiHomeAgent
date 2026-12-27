"""米家地暖温控器客户端：批量读取所有房间温控器的开关、当前温度、设定温度与阀门开合。"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from mijiaAPI import mijiaAPI

logger = logging.getLogger("mihome_agent.mijia")

# scdvb.airrtc.sc8601 实测 MIoT Spec 映射
PROP_POWER = (2, 1)         # bool: 温控器开关
PROP_MODE = (2, 2)          # uint: 0=自动, 1=手动, 2=防冻
PROP_TARGET_TEMP = (2, 3)   # uint: 设定温度 (℃)
PROP_CURRENT_TEMP = (3, 1)  # uint: 当前室温 (℃)
PROP_VALVE = (5, 1)         # uint: 0=关阀(Off), 1=开阀(On)


@dataclass
class ThermostatState:
    did: str
    room: str
    name: str
    model: str
    online: bool
    power_on: bool | None = None
    mode: int | None = None
    current_temp: float | None = None
    target_temp: float | None = None
    valve_open: bool | None = None
    valve_updated_at: int | None = None
    temp_updated_at: int | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class MijiaThermostatClient:
    def __init__(
        self,
        auth_path: Path,
        thermostat_models: Iterable[str] = ("scdvb.airrtc.sc8601",),
        device_refresh_interval_sec: int = 1800,
    ) -> None:
        self.auth_path = auth_path
        self.thermostat_models = set(thermostat_models)
        self.device_refresh_interval_sec = device_refresh_interval_sec
        self._api: mijiaAPI | None = None
        self._cached_devices: list[dict] = []
        self._last_device_refresh: float = 0.0

    def _ensure_api(self) -> mijiaAPI:
        if self._api is None:
            if not self.auth_path.exists():
                raise RuntimeError(
                    f"未找到米家凭证文件: {self.auth_path}，请先运行 scripts/probe_mijia.py 完成扫码登录。"
                )
            api = mijiaAPI(auth_data_path=str(self.auth_path))
            # Windows 中文环境 locale 可能为 "Chinese (Simplified)_China"，统一修正为标准 zh_CN
            if api.locale not in ("zh_CN", "zh_TW", "en_US"):
                api.locale = "zh_CN"
            self._api = api
        return self._api

    def refresh_devices(self, force: bool = False) -> list[dict]:
        now = time.time()
        if not force and self._cached_devices and (now - self._last_device_refresh) < self.device_refresh_interval_sec:
            return self._cached_devices

        api = self._ensure_api()
        did_to_room: dict[str, str] = {}
        for home in api.get_homes_list():
            for room in home.get("roomlist", []) or []:
                rname = room.get("name", "")
                for did in room.get("dids", []) or []:
                    did_to_room[str(did)] = rname

        devices = api.get_devices_list()
        matched: list[dict] = []
        for d in devices:
            model = d.get("model", "")
            if model in self.thermostat_models:
                did = str(d.get("did", ""))
                matched.append(
                    {
                        "did": did,
                        "name": d.get("name", "地暖温控器"),
                        "room": did_to_room.get(did, "未分配房间"),
                        "model": model,
                        "online": bool(d.get("isOnline", False)),
                    }
                )
        matched.sort(key=lambda x: (x["room"], x["did"]))
        self._cached_devices = matched
        self._last_device_refresh = now
        logger.info("已发现 %d 个地暖温控器: %s", len(matched), [m["room"] for m in matched])
        return matched

    def fetch_states(self) -> list[ThermostatState]:
        api = self._ensure_api()
        devices = self.refresh_devices()
        if not devices:
            return []

        req_params: list[dict] = []
        for dev in devices:
            did = dev["did"]
            for siid, piid in (PROP_POWER, PROP_MODE, PROP_TARGET_TEMP, PROP_CURRENT_TEMP, PROP_VALVE):
                req_params.append({"did": did, "siid": siid, "piid": piid})

        # 分批请求，每批最多 20 个属性，避免触发米家接口单次上限
        raw_results: dict[tuple[str, int, int], dict] = {}
        for i in range(0, len(req_params), 20):
            batch = req_params[i : i + 20]
            resp = api.get_devices_prop(batch)
            if isinstance(resp, dict):
                resp = [resp]
            for item in resp:
                raw_results[(str(item.get("did", "")), item.get("siid"), item.get("piid"))] = item

        states: list[ThermostatState] = []
        for dev in devices:
            did = dev["did"]
            st = ThermostatState(
                did=did,
                room=dev["room"],
                name=dev["name"],
                model=dev["model"],
                online=dev["online"],
            )

            p_power = raw_results.get((did, *PROP_POWER), {})
            p_mode = raw_results.get((did, *PROP_MODE), {})
            p_target = raw_results.get((did, *PROP_TARGET_TEMP), {})
            p_curr = raw_results.get((did, *PROP_CURRENT_TEMP), {})
            p_valve = raw_results.get((did, *PROP_VALVE), {})

            if p_power.get("code") == 0:
                st.power_on = bool(p_power.get("value"))
            if p_mode.get("code") == 0:
                st.mode = int(p_mode.get("value"))
            if p_target.get("code") == 0 and p_target.get("value") is not None:
                st.target_temp = float(p_target["value"])
            if p_curr.get("code") == 0 and p_curr.get("value") is not None:
                st.current_temp = float(p_curr["value"])
                st.temp_updated_at = p_curr.get("updateTime")
            if p_valve.get("code") == 0 and p_valve.get("value") is not None:
                st.valve_open = int(p_valve["value"]) == 1
                st.valve_updated_at = p_valve.get("updateTime")

            if st.valve_open is None:
                st.error = f"读取阀门状态失败(code={p_valve.get('code')})"
            states.append(st)

        return states
