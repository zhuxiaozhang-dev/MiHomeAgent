"""地暖与壁挂炉联动控制状态机（全关防抖停泵 + 三档动态采暖水温 + 冷却保护）。"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .boiler_client import BoilerState, DevotionBoilerClient
from .config import AppConfig, ConfigStore
from .mijia_client import MijiaThermostatClient, ThermostatState

logger = logging.getLogger("mihome_agent.controller")


@dataclass
class DecisionSnapshot:
    timestamp: str
    open_rooms: list[str]
    open_count: int
    total_rooms: int
    desired_winter: bool | None
    desired_temp: int | None
    action: str
    reason: str
    executed: bool
    dry_run: bool

    def to_dict(self) -> dict:
        return asdict(self)


class HeatingController:
    def __init__(
        self,
        config_store: ConfigStore,
        mijia_client: MijiaThermostatClient,
        boiler_client: DevotionBoilerClient,
        state_path: Path | None = None,
    ) -> None:
        self.config_store = config_store
        self.mijia = mijia_client
        self.boiler = boiler_client
        self.state_path = state_path

        self._state_lock = threading.RLock()
        self._poll_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        # 运行时状态缓存
        self.last_thermostats: list[ThermostatState] = []
        self.last_boiler: BoilerState | None = None
        self.last_decision: DecisionSnapshot | None = None
        self.last_mijia_error: str | None = None
        self.last_boiler_error: str | None = None
        self.last_poll_at: float = 0.0

        # 防抖、冷却与断网防失温计时器
        self._all_closed_since: float | None = None
        self._any_open_since: float | None = None
        self._last_season_switch_at: float = 0.0
        self._last_temp_change_at: float = 0.0
        self._mijia_down_since: float | None = None
        self._last_valve_open_at: float = 0.0
        self._last_state_saved_at: float = 0.0
        self._load_runtime_state()

        # 最近 100 条控制与事件日志
        self.events: deque[dict[str, Any]] = deque(maxlen=100)

    def _load_runtime_state(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            self._last_valve_open_at = float(raw.get("last_valve_open_at", 0.0) or 0.0)
        except Exception as exc:
            logger.warning("读取运行时状态文件失败: %s", exc)

    def _save_runtime_state(self, force: bool = False) -> None:
        if not self.state_path:
            return
        now = time.time()
        if not force and (now - self._last_state_saved_at) < 300:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps({"last_valve_open_at": self._last_valve_open_at}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._last_state_saved_at = now
        except Exception as exc:
            logger.warning("保存运行时状态文件失败: %s", exc)

    def _record_event(self, level: str, message: str) -> None:
        entry = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "level": level,
            "message": message,
        }
        with self._state_lock:
            self.events.appendleft(entry)
        if level == "ERROR":
            logger.error(message)
        elif level == "WARN":
            logger.warning(message)
        else:
            logger.info(message)

    def compute_target_temp(self, open_count: int, cfg: AppConfig) -> int:
        if cfg.manual_temp_override:
            return cfg.manual_target_temp
        if open_count <= 1:
            return cfg.temp_1_room
        if open_count == 2:
            return cfg.temp_2_rooms
        return cfg.temp_3plus_rooms

    def run_once(self) -> dict[str, Any]:
        """执行一次完整的「采集 -> 决策 ->（可选）下发指令」周期。

        注意：网络 I/O 仅持 _poll_lock，不持 _state_lock，确保 Web /api/status 永远毫秒级响应。
        """
        with self._poll_lock:
            cfg = self.config_store.get()
            now = time.time()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # 1. 采集米家温控器状态（不持 _state_lock）
            thermostats: list[ThermostatState] = []
            mijia_ok = False
            mijia_err: str | None = None
            try:
                thermostats = self.mijia.fetch_states()
                mijia_ok = True
            except Exception as exc:
                mijia_err = str(exc)
                self._record_event("ERROR", f"读取米家温控器失败: {exc}")

            with self._state_lock:
                if mijia_ok:
                    self.last_thermostats = thermostats
                self.last_mijia_error = mijia_err

            # 2. 采集壁挂炉状态（不持 _state_lock）
            boiler: BoilerState | None = None
            boiler_ok = False
            boiler_err: str | None = None
            try:
                self.boiler.device_id = cfg.boiler_device_id
                boiler = self.boiler.fetch_state(trigger_select=True)
                boiler_ok = True
            except Exception as exc:
                boiler_err = str(exc)
                self._record_event("ERROR", f"读取壁挂炉状态失败: {exc}")

            with self._state_lock:
                if boiler_ok and boiler is not None:
                    self.last_boiler = boiler
                self.last_boiler_error = boiler_err
                self.last_poll_at = now

            # 数据不完整时：检查是否触发「断网超 30 分钟 + 24h 内开过阀 + 夏季模式 -> 回退冬季 45℃」防失温保护
            if not mijia_ok or not thermostats:
                if self._mijia_down_since is None:
                    self._mijia_down_since = now
                down_elapsed = now - self._mijia_down_since
                had_open_recently = (
                    self._last_valve_open_at > 0
                    and (self._mijia_down_since - self._last_valve_open_at) <= cfg.heating_season_window_sec
                )

                if (
                    cfg.auto_control_enabled
                    and boiler_ok
                    and boiler is not None
                    and boiler.online
                    and not boiler.dhw_active
                    and not boiler.winter_mode
                    and had_open_recently
                ):
                    if down_elapsed < cfg.offline_fallback_delay_sec:
                        remain = int(cfg.offline_fallback_delay_sec - down_elapsed)
                        self._set_decision(
                            DecisionSnapshot(
                                timestamp=now_str,
                                open_rooms=[],
                                open_count=0,
                                total_rooms=len(thermostats),
                                desired_winter=True,
                                desired_temp=cfg.offline_fallback_temp,
                                action="OFFLINE_WAIT_FALLBACK",
                                reason=(
                                    f"米家断连且壁挂炉处于夏季模式（24h内有开阀记录），"
                                    f"若持续断连 {remain} 秒后将自动切冬季 {cfg.offline_fallback_temp}℃ 防失温"
                                ),
                                executed=False,
                                dry_run=cfg.dry_run,
                            )
                        )
                        return self.get_snapshot()

                    fallback_temp = cfg.offline_fallback_temp
                    msg = (
                        f"米家连续断连超过 {int(down_elapsed // 60)} 分钟且 24h 内有开阀记录 -> "
                        f"触发防失温保护：切回冬季模式并设定采暖水温 {fallback_temp}℃"
                    )
                    executed = False
                    if cfg.dry_run:
                        self._record_event("WARN", f"[模拟] {msg}")
                    else:
                        self.boiler.set_winter_mode(True)
                        self._last_season_switch_at = now
                        time.sleep(1.0)
                        self.boiler.set_heating_temperature(fallback_temp)
                        self._last_temp_change_at = now
                        executed = True
                        self._record_event("WARN", f"[执行] {msg}")
                    self._set_decision(
                        DecisionSnapshot(
                            timestamp=now_str,
                            open_rooms=[],
                            open_count=0,
                            total_rooms=len(thermostats),
                            desired_winter=True,
                            desired_temp=fallback_temp,
                            action="OFFLINE_FALLBACK_WINTER",
                            reason=msg,
                            executed=executed,
                            dry_run=cfg.dry_run,
                        )
                    )
                    return self.get_snapshot()

                self._set_decision(
                    DecisionSnapshot(
                        timestamp=now_str,
                        open_rooms=[],
                        open_count=0,
                        total_rooms=len(thermostats),
                        desired_winter=None,
                        desired_temp=None,
                        action="HOLD",
                        reason="米家温控器数据异常或为空，保持壁挂炉当前状态",
                        executed=False,
                        dry_run=cfg.dry_run,
                    )
                )
                return self.get_snapshot()

            # 米家数据恢复正常，清零断连计时器
            self._mijia_down_since = None

            valid_valves = [t for t in thermostats if t.online and t.valve_open is not None]
            if not valid_valves:
                self._set_decision(
                    DecisionSnapshot(
                        timestamp=now_str,
                        open_rooms=[],
                        open_count=0,
                        total_rooms=len(thermostats),
                        desired_winter=None,
                        desired_temp=None,
                        action="HOLD",
                        reason="所有温控器离线或阀门状态不可读，跳过控制防止误停炉",
                        executed=False,
                        dry_run=cfg.dry_run,
                    )
                )
                return self.get_snapshot()

            open_rooms = [t.room for t in valid_valves if t.valve_open]
            open_count = len(open_rooms)

            # 更新防抖计时器 & 记录最近一次开阀时间（用于判定是否处于取暖季）
            if open_count == 0:
                if self._last_valve_open_at <= 0:
                    # 首次启动时若全部恰好关阀，用最近 24h 内发生过阀门动作的时间戳反推取暖季状态
                    recent_ts = [
                        float(t.valve_updated_at)
                        for t in valid_valves
                        if t.valve_updated_at and (now - float(t.valve_updated_at)) <= cfg.heating_season_window_sec
                    ]
                    if recent_ts:
                        self._last_valve_open_at = max(recent_ts)
                        self._save_runtime_state(force=True)
                if self._all_closed_since is None:
                    self._all_closed_since = now
                self._any_open_since = None
            else:
                was_never_recorded = self._last_valve_open_at <= 0
                self._last_valve_open_at = now
                self._save_runtime_state(force=was_never_recorded)
                if self._any_open_since is None:
                    self._any_open_since = now
                self._all_closed_since = None

            if not boiler_ok or boiler is None or not boiler.online:
                self._set_decision(
                    DecisionSnapshot(
                        timestamp=now_str,
                        open_rooms=open_rooms,
                        open_count=open_count,
                        total_rooms=len(thermostats),
                        desired_winter=(open_count > 0),
                        desired_temp=self.compute_target_temp(open_count, cfg) if open_count > 0 else None,
                        action="HOLD",
                        reason="壁挂炉离线或状态读取失败，暂不下发指令",
                        executed=False,
                        dry_run=cfg.dry_run,
                    )
                )
                return self.get_snapshot()

            if not cfg.auto_control_enabled:
                self._set_decision(
                    DecisionSnapshot(
                        timestamp=now_str,
                        open_rooms=open_rooms,
                        open_count=open_count,
                        total_rooms=len(thermostats),
                        desired_winter=(open_count > 0),
                        desired_temp=self.compute_target_temp(open_count, cfg) if open_count > 0 else None,
                        action="PAUSED",
                        reason="自动联动已关闭（手动暂停中）",
                        executed=False,
                        dry_run=cfg.dry_run,
                    )
                )
                return self.get_snapshot()

            if boiler.dhw_active:
                self._set_decision(
                    DecisionSnapshot(
                        timestamp=now_str,
                        open_rooms=open_rooms,
                        open_count=open_count,
                        total_rooms=len(thermostats),
                        desired_winter=boiler.winter_mode,
                        desired_temp=int(boiler.target_temp) if boiler.target_temp else None,
                        action="HOLD",
                        reason="当前正在使用生活热水（卫浴优先），暂缓调节采暖",
                        executed=False,
                        dry_run=cfg.dry_run,
                    )
                )
                return self.get_snapshot()

            # 3. 决策：情况 A — 全部关阀
            if open_count == 0:
                closed_elapsed = now - (self._all_closed_since or now)
                if not boiler.winter_mode:
                    self._set_decision(
                        DecisionSnapshot(
                            timestamp=now_str,
                            open_rooms=[],
                            open_count=0,
                            total_rooms=len(thermostats),
                            desired_winter=False,
                            desired_temp=None,
                            action="NOOP",
                            reason="全部房间已关阀，壁挂炉已处于夏季模式（停泵待机）",
                            executed=False,
                            dry_run=cfg.dry_run,
                        )
                    )
                elif closed_elapsed < cfg.all_closed_delay_sec:
                    remain = int(cfg.all_closed_delay_sec - closed_elapsed)
                    self._set_decision(
                        DecisionSnapshot(
                            timestamp=now_str,
                            open_rooms=[],
                            open_count=0,
                            total_rooms=len(thermostats),
                            desired_winter=False,
                            desired_temp=None,
                            action="WAIT_DEBOUNCE",
                            reason=f"全部房间已关阀，防抖等待中（还剩 {remain} 秒后切夏季模式停泵）",
                            executed=False,
                            dry_run=cfg.dry_run,
                        )
                    )
                elif (now - self._last_season_switch_at) < cfg.min_season_switch_interval_sec:
                    remain = int(cfg.min_season_switch_interval_sec - (now - self._last_season_switch_at))
                    self._set_decision(
                        DecisionSnapshot(
                            timestamp=now_str,
                            open_rooms=[],
                            open_count=0,
                            total_rooms=len(thermostats),
                            desired_winter=False,
                            desired_temp=None,
                            action="WAIT_COOLDOWN",
                            reason=f"距上次模式切换不足冷却时间（还剩 {remain} 秒）",
                            executed=False,
                            dry_run=cfg.dry_run,
                        )
                    )
                else:
                    msg = "全部房间持续关阀达标 -> 切换壁挂炉为夏季模式（关闭采暖泵）"
                    executed = False
                    if cfg.dry_run:
                        self._record_event("INFO", f"[模拟] {msg}")
                    else:
                        self.boiler.set_winter_mode(False)
                        self._last_season_switch_at = now
                        executed = True
                        self._record_event("INFO", f"[执行] {msg}")
                    self._set_decision(
                        DecisionSnapshot(
                            timestamp=now_str,
                            open_rooms=[],
                            open_count=0,
                            total_rooms=len(thermostats),
                            desired_winter=False,
                            desired_temp=None,
                            action="SET_SUMMER",
                            reason=msg,
                            executed=executed,
                            dry_run=cfg.dry_run,
                        )
                    )
                return self.get_snapshot()

            # 4. 决策：情况 B — 有房间开阀（open_count >= 1）
            desired_temp = self.compute_target_temp(open_count, cfg)
            open_elapsed = now - (self._any_open_since or now)

            # 4.1 若当前处于夏季模式，先切回冬季模式
            if not boiler.winter_mode:
                if open_elapsed < cfg.any_open_delay_sec:
                    remain = int(cfg.any_open_delay_sec - open_elapsed)
                    self._set_decision(
                        DecisionSnapshot(
                            timestamp=now_str,
                            open_rooms=open_rooms,
                            open_count=open_count,
                            total_rooms=len(thermostats),
                            desired_winter=True,
                            desired_temp=desired_temp,
                            action="WAIT_DEBOUNCE",
                            reason=f"{open_count} 屋开阀({','.join(open_rooms)})，防抖等待 {remain} 秒后切回冬季模式",
                            executed=False,
                            dry_run=cfg.dry_run,
                        )
                    )
                elif (now - self._last_season_switch_at) < cfg.min_season_switch_interval_sec:
                    remain = int(cfg.min_season_switch_interval_sec - (now - self._last_season_switch_at))
                    self._set_decision(
                        DecisionSnapshot(
                            timestamp=now_str,
                            open_rooms=open_rooms,
                            open_count=open_count,
                            total_rooms=len(thermostats),
                            desired_winter=True,
                            desired_temp=desired_temp,
                            action="WAIT_COOLDOWN",
                            reason=f"{open_count} 屋开阀，但处于模式切换冷却期（还剩 {remain} 秒）",
                            executed=False,
                            dry_run=cfg.dry_run,
                        )
                    )
                else:
                    msg = f"{open_count} 屋开阀({','.join(open_rooms)}) -> 切回冬季模式，并准备设定水温 {desired_temp}℃"
                    executed = False
                    if cfg.dry_run:
                        self._record_event("INFO", f"[模拟] {msg}")
                    else:
                        self.boiler.set_winter_mode(True)
                        self._last_season_switch_at = now
                        time.sleep(1.0)
                        if boiler.target_temp is None or int(round(boiler.target_temp)) != desired_temp:
                            self.boiler.set_heating_temperature(desired_temp)
                            self._last_temp_change_at = now
                        executed = True
                        self._record_event("INFO", f"[执行] {msg}")
                    self._set_decision(
                        DecisionSnapshot(
                            timestamp=now_str,
                            open_rooms=open_rooms,
                            open_count=open_count,
                            total_rooms=len(thermostats),
                            desired_winter=True,
                            desired_temp=desired_temp,
                            action="SET_WINTER_AND_TEMP",
                            reason=msg,
                            executed=executed,
                            dry_run=cfg.dry_run,
                        )
                    )
                return self.get_snapshot()

            # 4.2 已处于冬季模式，检查是否需要调整采暖水温
            current_set = int(round(boiler.target_temp)) if boiler.target_temp is not None else None
            if current_set == desired_temp:
                self._set_decision(
                    DecisionSnapshot(
                        timestamp=now_str,
                        open_rooms=open_rooms,
                        open_count=open_count,
                        total_rooms=len(thermostats),
                        desired_winter=True,
                        desired_temp=desired_temp,
                        action="NOOP",
                        reason=f"{open_count} 屋开阀({','.join(open_rooms)})，目标水温已是 {desired_temp}℃，无需调整",
                        executed=False,
                        dry_run=cfg.dry_run,
                    )
                )
            elif (now - self._last_temp_change_at) < cfg.min_temp_change_interval_sec:
                remain = int(cfg.min_temp_change_interval_sec - (now - self._last_temp_change_at))
                self._set_decision(
                    DecisionSnapshot(
                        timestamp=now_str,
                        open_rooms=open_rooms,
                        open_count=open_count,
                        total_rooms=len(thermostats),
                        desired_winter=True,
                        desired_temp=desired_temp,
                        action="WAIT_TEMP_COOLDOWN",
                        reason=f"需要调温 {current_set}℃ -> {desired_temp}℃，调温冷却中（还剩 {remain} 秒）",
                        executed=False,
                        dry_run=cfg.dry_run,
                    )
                )
            else:
                tier = "手动锁定" if cfg.manual_temp_override else (
                    "1屋档" if open_count == 1 else ("2屋档" if open_count == 2 else "多屋档")
                )
                msg = f"{open_count} 屋开阀({','.join(open_rooms)}) [{tier}] -> 采暖目标水温 {current_set}℃ 调整为 {desired_temp}℃"
                executed = False
                if cfg.dry_run:
                    self._record_event("INFO", f"[模拟] {msg}")
                else:
                    self.boiler.set_heating_temperature(desired_temp)
                    self._last_temp_change_at = now
                    executed = True
                    self._record_event("INFO", f"[执行] {msg}")
                self._set_decision(
                    DecisionSnapshot(
                        timestamp=now_str,
                        open_rooms=open_rooms,
                        open_count=open_count,
                        total_rooms=len(thermostats),
                        desired_winter=True,
                        desired_temp=desired_temp,
                        action="SET_TEMP",
                        reason=msg,
                        executed=executed,
                        dry_run=cfg.dry_run,
                    )
                )
            return self.get_snapshot()

    def _set_decision(self, decision: DecisionSnapshot) -> None:
        with self._state_lock:
            self.last_decision = decision

    def manual_set_temp(self, temp: int) -> dict[str, Any]:
        with self._poll_lock:
            self.boiler.set_heating_temperature(temp)
            self._last_temp_change_at = time.time()
            self._record_event("INFO", f"[手动指令] 下发壁挂炉采暖水温 -> {temp}℃")
        return self.run_once()

    def manual_set_winter(self, winter: bool) -> dict[str, Any]:
        with self._poll_lock:
            self.boiler.set_winter_mode(winter)
            self._last_season_switch_at = time.time()
            label = "冬季模式（开启采暖）" if winter else "夏季模式（关闭采暖）"
            self._record_event("INFO", f"[手动指令] 下发壁挂炉模式 -> {label}")
        return self.run_once()

    def get_snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "config": asdict(self.config_store.get()),
                "token_info": self.boiler.token_info(),
                "thermostats": [t.to_dict() for t in self.last_thermostats],
                "boiler": self.last_boiler.to_dict() if self.last_boiler else None,
                "decision": self.last_decision.to_dict() if self.last_decision else None,
                "mijia_error": self.last_mijia_error,
                "boiler_error": self.last_boiler_error,
                "last_poll_at": self.last_poll_at,
                "last_valve_open_at": self._last_valve_open_at,
                "events": list(self.events),
            }

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="heating-loop", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        self._record_event("INFO", "联动控制循环已启动")
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception as exc:
                self._record_event("ERROR", f"控制循环未捕获异常: {exc}")
            interval = self.config_store.get().poll_interval_sec
            self._stop_event.wait(timeout=interval)
