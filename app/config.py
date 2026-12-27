"""持久化配置管理（支持 Web 界面实时修改并原子写入 config.json）。"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

TEMP_MIN_ALLOWED = 40
TEMP_MAX_ALLOWED = 50


@dataclass
class AppConfig:
    # 运行模式：默认 dry_run=True（只监控与模拟决策，不向壁挂炉发控制指令）
    dry_run: bool = True
    # 是否启用自动联动控制
    auto_control_enabled: bool = True
    # 轮询周期（秒）
    poll_interval_sec: int = 30

    # 三档动态采暖水温（限制在 40 ~ 50℃）
    temp_1_room: int = 42
    temp_2_rooms: int = 45
    temp_3plus_rooms: int = 49

    # 手动覆写：开启后自动策略不再修改水温，直接维持 manual_target_temp
    manual_temp_override: bool = False
    manual_target_temp: int = 45

    # 全关停泵 / 开阀启动防抖与冷却参数（秒）
    all_closed_delay_sec: int = 300        # 全部关阀持续 5 分钟 -> 切夏季模式停泵
    any_open_delay_sec: int = 60           # 任一开阀持续 1 分钟 -> 切冬季模式启动
    min_season_switch_interval_sec: int = 600  # 两次冬夏切换最小间隔 10 分钟
    min_temp_change_interval_sec: int = 180    # 两次调水温最小间隔 3 分钟

    # 断网防失温兜底策略：若米家云端断连超 30 分钟且 24 小时内开过阀（处于取暖季），
    # 此时若壁挂炉恰好停在夏季模式，则本地自动切回冬季 45℃ 保障供暖
    offline_fallback_delay_sec: int = 1800
    heating_season_window_sec: int = 86400
    offline_fallback_temp: int = 45

    # 壁挂炉通信模式: "mqtt_relay" (本地透明 MQTT 中继，永久免 Token) 或 "cloud_api" (微信小程序 Token 备用)
    boiler_mode: str = "mqtt_relay"
    boiler_device_id: int = 10000
    boiler_base_url: str = "https://dszk.devotiongroup.com"
    mqtt_listen_host: str = "0.0.0.0"
    mqtt_listen_port: int = 18830
    mqtt_upstream_host: str = "WGE6O70WRE.iotcloud.tencentdevices.com"
    mqtt_upstream_port: int = 1883
    mqtt_product_id: str = "WGE6O70WRE"
    mqtt_device_sn: str = "sd-00000000"
    # 允许被控制的温控器型号（默认匹配家中 6 个地暖温控器）
    thermostat_models: list[str] = field(default_factory=lambda: ["scdvb.airrtc.sc8601"])

    # Web 控制台监听地址
    web_host: str = "0.0.0.0"
    web_port: int = 8099

    def clamp_and_validate(self) -> None:
        if self.boiler_mode not in ("mqtt_relay", "cloud_api"):
            self.boiler_mode = "mqtt_relay"
        self.temp_1_room = max(TEMP_MIN_ALLOWED, min(TEMP_MAX_ALLOWED, int(self.temp_1_room)))
        self.temp_2_rooms = max(TEMP_MIN_ALLOWED, min(TEMP_MAX_ALLOWED, int(self.temp_2_rooms)))
        self.temp_3plus_rooms = max(TEMP_MIN_ALLOWED, min(TEMP_MAX_ALLOWED, int(self.temp_3plus_rooms)))
        self.manual_target_temp = max(TEMP_MIN_ALLOWED, min(TEMP_MAX_ALLOWED, int(self.manual_target_temp)))
        self.poll_interval_sec = max(10, min(300, int(self.poll_interval_sec)))
        self.all_closed_delay_sec = max(30, min(3600, int(self.all_closed_delay_sec)))
        self.any_open_delay_sec = max(0, min(1800, int(self.any_open_delay_sec)))
        self.min_season_switch_interval_sec = max(60, min(7200, int(self.min_season_switch_interval_sec)))
        self.min_temp_change_interval_sec = max(30, min(3600, int(self.min_temp_change_interval_sec)))
        self.offline_fallback_delay_sec = max(60, min(86400, int(self.offline_fallback_delay_sec)))
        self.heating_season_window_sec = max(3600, min(7 * 86400, int(self.heating_season_window_sec)))
        self.offline_fallback_temp = max(TEMP_MIN_ALLOWED, min(TEMP_MAX_ALLOWED, int(self.offline_fallback_temp)))
        self.boiler_device_id = int(self.boiler_device_id)
        self.mqtt_listen_port = max(1024, min(65535, int(self.mqtt_listen_port)))
        self.mqtt_upstream_port = max(1, min(65535, int(self.mqtt_upstream_port)))
        self.web_port = max(1024, min(65535, int(self.web_port)))


class ConfigStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._config = self._load()

    def _load(self) -> AppConfig:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                valid_fields = {k for k in AppConfig.__dataclass_fields__}
                filtered = {k: v for k, v in raw.items() if k in valid_fields}
                cfg = AppConfig(**filtered)
                cfg.clamp_and_validate()
                return cfg
            except Exception:
                pass
        cfg = AppConfig()
        cfg.clamp_and_validate()
        self._save_unlocked(cfg)
        return cfg

    def _save_unlocked(self, cfg: AppConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(cfg), ensure_ascii=False, indent=2)
        tmp = self.path.with_suffix(".json.tmp")
        try:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            # Docker 单文件挂载时 rename 会触发 EBUSY，回退为原地写入
            tmp.unlink(missing_ok=True)
            self.path.write_text(payload, encoding="utf-8")

    def get(self) -> AppConfig:
        with self._lock:
            return AppConfig(**asdict(self._config))

    def update(self, patch: dict[str, Any]) -> AppConfig:
        with self._lock:
            data = asdict(self._config)
            for k, v in patch.items():
                if k in data:
                    data[k] = v
            cfg = AppConfig(**data)
            cfg.clamp_and_validate()
            self._config = cfg
            self._save_unlocked(cfg)
            return AppConfig(**asdict(self._config))
