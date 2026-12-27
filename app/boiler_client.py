"""小松鼠壁挂炉（迪森智慧家庭）云端客户端。

重要协议细节（已抓包实测核实）：
1. 查询接口 bgl_get 返回的 season 字段：
   - season == False -> 冬季模式（采暖开启）
   - season == True  -> 夏季模式（采暖关闭，仅生活热水）
2. 控制接口 BGL_Season 下发的 season 参数与返回值相反：
   - season=true  -> 切换为冬季模式（开启采暖）
   - season=false -> 切换为夏季模式（关闭采暖）
3. room_temperature 实际为当前采暖出水温度，preset_temperature 为采暖设定温度。
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import requests

from .config import TEMP_MAX_ALLOWED, TEMP_MIN_ALLOWED

logger = logging.getLogger("mihome_agent.boiler")


@dataclass
class BoilerState:
    device_id: int
    device_name: str = ""
    device_sn: str = ""
    online: bool = False
    power_on: bool = False
    winter_mode: bool = False          # True=冬季(采暖开), False=夏季(采暖关)
    heating_active: bool = False       # iscainuan（采暖循环/工作状态）
    burning: bool = False              # 火焰/燃烧状态（实测 MQTT b12.bit3 & b6.bit0..1）
    dhw_active: bool = False           # isweiyu（正在用生活热水）
    water_temp: float | None = None    # room_temperature（实际为采暖出水温度）
    target_temp: float | None = None   # preset_temperature（采暖设定水温）
    dhw_temp: float | None = None      # weiyuwendu
    dhw_target_temp: float | None = None
    heat_temp_min: int = 35
    heat_temp_max: int = 60
    rssi: str = ""
    raw_status_flags: str = ""         # 原始状态字节摘要（便于与面板火焰图标核对）
    is_fault: bool = False
    error_code: str = ""
    error_msg: str = ""
    fetched_at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def parse_jwt_expiry(token: str) -> int | None:
    """解析 JWT 的 exp Unix 时间戳（不校验签名，仅用于倒计时提示）。"""
    try:
        parts = token.strip().split(".")
        if len(parts) < 2:
            return None
        payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))
        exp = payload.get("exp")
        return int(exp) if exp is not None else None
    except Exception:
        return None


class DevotionBoilerClient:
    def __init__(
        self,
        token_path: Path,
        device_id: int = 10000,
        base_url: str = "https://dszk.devotiongroup.com",
        timeout: int = 10,
    ) -> None:
        self.token_path = token_path
        self.device_id = device_id
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._lock = threading.RLock()
        self._token = self._load_token()
        self._session = requests.Session()
        self._session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36 MicroMessenger/7.0.20.1781"
                ),
                "Content-Type": "application/json",
                "Accept": "*/*",
                "Referer": "https://servicewechat.com/wx8eec9922046e2573/152/page-frame.html",
            }
        )

    def _load_token(self) -> str:
        if self.token_path.exists():
            raw = self.token_path.read_text(encoding="utf-8").strip()
            if raw.lower().startswith("bearer "):
                raw = raw[7:].strip()
            return raw
        return ""

    def set_token(self, token: str) -> dict:
        cleaned = token.strip()
        if cleaned.lower().startswith("bearer "):
            cleaned = cleaned[7:].strip()
        with self._lock:
            self._token = cleaned
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(cleaned, encoding="utf-8")
            return self.token_info()

    def token_info(self) -> dict:
        with self._lock:
            tok = self._token
        exp = parse_jwt_expiry(tok) if tok else None
        now = int(time.time())
        remaining = (exp - now) if exp is not None else None
        return {
            "mode": "cloud_api",
            "has_token": bool(tok),
            "exp_timestamp": exp,
            "remaining_sec": remaining,
            "expired": (remaining is not None and remaining <= 0) or (not tok),
        }

    def _get(self, path: str, params: dict) -> dict:
        with self._lock:
            tok = self._token
        if not tok:
            raise RuntimeError("未配置壁挂炉 Token，请先在控制台粘贴有效 Bearer Token。")

        url = f"{self.base_url}{path}"
        resp = self._session.get(
            url,
            params=params,
            headers={"Authorization": f"Bearer {tok}"},
            timeout=self.timeout,
        )
        if resp.status_code == 401:
            raise PermissionError("壁挂炉 Token 已过期或无效（HTTP 401），请更新 Token。")
        resp.raise_for_status()
        body = resp.json()
        code = body.get("code")
        if code == 401:
            raise PermissionError(f"壁挂炉 Token 已过期或无效（code=401: {body.get('msg')}）")
        if code != 200:
            raise RuntimeError(f"壁挂炉接口返回异常: code={code}, msg={body.get('msg')}")
        return body

    def trigger_refresh(self) -> None:
        """调用 bglSelect 通知壁挂炉上报最新状态。"""
        self._get("/web/api/commandbgl/bglSelect", {"deviceId": self.device_id})

    def fetch_state(self, trigger_select: bool = True) -> BoilerState:
        if trigger_select:
            try:
                self.trigger_refresh()
                time.sleep(0.5)
            except PermissionError:
                raise
            except Exception as exc:
                logger.warning("调用 bglSelect 失败，继续尝试 bgl_get: %s", exc)

        body = self._get("/web/api/commandbgl/bgl_get", {"deviceId": self.device_id})
        d = body.get("data") or {}
        # 实测核实：bgl_get 返回 season=False 为冬季(采暖开)，season=True 为夏季(采暖关)
        season_flag = bool(d.get("season", False))
        return BoilerState(
            device_id=int(d.get("deviceid", self.device_id)),
            device_name=str(d.get("deviceName", "")),
            device_sn=str(d.get("deviceSn", "")),
            online=bool(d.get("online", False)),
            power_on=bool(d.get("switchs", False)),
            winter_mode=(not season_flag),
            heating_active=bool(d.get("iscainuan", False)),
            burning=bool(d.get("isfire", False) or d.get("isHeating", False)),
            dhw_active=bool(d.get("isweiyu", False)),
            water_temp=d.get("room_temperature"),
            target_temp=d.get("preset_temperature"),
            dhw_temp=d.get("weiyuwendu"),
            dhw_target_temp=d.get("weiyutarget"),
            heat_temp_min=int(d.get("heatTempMin", 35)),
            heat_temp_max=int(d.get("heatTempMax", 60)),
            rssi=str(d.get("rssi", "")),
            is_fault=bool(d.get("isfault", False)),
            error_code=str(d.get("errorCode", "")),
            error_msg=str(d.get("error", "")),
            fetched_at=time.time(),
        )

    def set_heating_temperature(self, temp: int) -> bool:
        safe_temp = max(TEMP_MIN_ALLOWED, min(TEMP_MAX_ALLOWED, int(temp)))
        body = self._get(
            "/web/api/commandbgl/bgl_tj",
            {"deviceId": self.device_id, "value": safe_temp},
        )
        logger.info("已下发壁挂炉采暖目标水温: %d℃ -> %s", safe_temp, body.get("data"))
        return bool(body.get("data", False))

    def set_winter_mode(self, winter: bool) -> bool:
        """切换冬季(采暖开)/夏季(采暖关)模式。

        实测核实：下发参数 season=true -> 冬季模式；season=false -> 夏季模式。
        """
        param = "true" if winter else "false"
        body = self._get(
            "/web/api/commandbgl/BGL_Season",
            {"deviceId": self.device_id, "season": param},
        )
        mode_name = "冬季（开启采暖）" if winter else "夏季（关闭采暖）"
        logger.info("已下发壁挂炉模式切换: %s (season=%s) -> %s", mode_name, param, body.get("data"))
        return bool(body.get("data", False))
