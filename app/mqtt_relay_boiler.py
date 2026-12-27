"""本地透明 MQTT 中继壁挂炉客户端（永久免微信 Token，同时保留小程序正常在线）。

设计要点：
1. 监听本机 TCP 端口（默认 0.0.0.0:18830），接收 Padavan 转发过来的壁挂炉 1883 连接；
2. 正常情况下与腾讯云 IoT Hub (163.177.6.96:1883) 建立上游连接并双向按完整 MQTT 报文边界透传；
3. 旁路解析 `$shadow/operation/...` 上报的 28 字节状态帧（带 CRC-8 校验），实时更新壁挂炉状态；
4. 下发查询/调温/切冬夏指令时，在 `boiler_write_lock` 保护下按完整 MQTT 报文边界向壁挂炉注入
   QoS 0 PUBLISH 帧，绝不会与上游转发报文交错损坏 TCP 流；
5. 若外网/腾讯云临时不可达，自动降级为本地离线兜底应答（CONNACK/SUBACK/PINGRESP），
   保障断网期间本地地暖联动依然可用，并在周期后自动恢复云端透传。
"""

from __future__ import annotations

import json
import logging
import socket
import struct
import threading
import time

from .boiler_client import BoilerState
from .boiler_protocol import (
    build_query_hex,
    build_set_temp_hex,
    build_set_winter_hex,
    decode_uplink_hex,
)

logger = logging.getLogger("mihome_agent.mqtt_relay")


def encode_varint(length: int) -> bytes:
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length > 0:
            byte |= 0x80
        out.append(byte)
        if length == 0:
            break
    return bytes(out)


def decode_varint(buf: bytearray, offset: int) -> tuple[int, int] | None:
    multiplier = 1
    value = 0
    idx = offset
    while True:
        if idx >= len(buf):
            return None
        b = buf[idx]
        idx += 1
        value += (b & 0x7F) * multiplier
        if (b & 0x80) == 0:
            return value, idx
        multiplier *= 128
        if multiplier > 128 * 128 * 128:
            raise ValueError("Invalid MQTT remaining length")


def extract_mqtt_packets(buf: bytearray) -> list[tuple[int, int, bytes, bytes]]:
    """从字节缓冲中切出所有完整 MQTT 报文: [(pkt_type, flags, body, raw_packet), ...]"""
    packets: list[tuple[int, int, bytes, bytes]] = []
    while len(buf) >= 2:
        header = buf[0]
        pkt_type = (header >> 4) & 0x0F
        flags = header & 0x0F
        res = decode_varint(buf, 1)
        if res is None:
            break
        rem_len, body_start = res
        total_len = body_start + rem_len
        if len(buf) < total_len:
            break
        raw = bytes(buf[:total_len])
        body = bytes(buf[body_start:total_len])
        del buf[:total_len]
        packets.append((pkt_type, flags, body, raw))
    return packets


def build_mqtt_publish_qos0(topic: str, payload_bytes: bytes) -> bytes:
    topic_b = topic.encode("utf-8")
    body = struct.pack("!H", len(topic_b)) + topic_b + payload_bytes
    return bytes([0x30]) + encode_varint(len(body)) + body


def parse_publish_topic_payload(flags: int, body: bytes) -> tuple[str, bytes] | None:
    if len(body) < 2:
        return None
    tlen = struct.unpack("!H", body[:2])[0]
    off = 2
    if off + tlen > len(body):
        return None
    topic = body[off : off + tlen].decode("utf-8", errors="replace")
    off += tlen
    qos = (flags >> 1) & 0x03
    if qos > 0:
        if off + 2 > len(body):
            return None
        off += 2
    return topic, body[off:]


class MqttRelayBoilerClient:
    """内置透明 MQTT 中继服务器，并对外提供与 DevotionBoilerClient 一致的读写接口。"""

    def __init__(
        self,
        listen_host: str = "0.0.0.0",
        listen_port: int = 18830,
        upstream_host: str = "163.177.6.96",
        upstream_port: int = 1883,
        product_id: str = "WGE6O70WRE",
        device_sn: str = "sd-00000000",
        device_id: int = 10000,
    ) -> None:
        self.listen_host = listen_host
        self.listen_port = listen_port
        self.upstream_host = upstream_host
        self.upstream_port = upstream_port
        self.product_id = product_id
        self.device_sn = device_sn
        self.device_id = device_id

        self.data_topic = f"{product_id}/{device_sn}/data"
        self.shadow_topic = f"$shadow/operation/{product_id}/{device_sn}"

        self._stop_event = threading.Event()
        self._server_sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None

        self._conn_lock = threading.RLock()
        self._boiler_write_lock = threading.Lock()
        self._active_boiler_sock: socket.socket | None = None
        self._active_conn_id: int = 0
        self._active_peer: str = ""
        self._upstream_connected: bool = False
        self._connected_at: float = 0.0

        self._state_lock = threading.RLock()
        self._state_updated = threading.Event()
        self._latest_state: BoilerState | None = None
        self._last_rx_at: float = 0.0

    def start(self) -> None:
        if self._accept_thread and self._accept_thread.is_alive():
            return
        self._stop_event.clear()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.listen_host, self.listen_port))
        srv.listen(8)
        srv.settimeout(1.0)
        self._server_sock = srv
        self._accept_thread = threading.Thread(
            target=self._accept_loop, name="mqtt-relay-accept", daemon=True
        )
        self._accept_thread.start()
        logger.info(
            "本地透明 MQTT 中继已启动: %s:%d -> %s:%d (设备 %s)",
            self.listen_host,
            self.listen_port,
            self.upstream_host,
            self.upstream_port,
            self.device_sn,
        )

    def stop(self) -> None:
        self._stop_event.set()
        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass
        with self._conn_lock:
            if self._active_boiler_sock:
                try:
                    self._active_boiler_sock.close()
                except OSError:
                    pass
                self._active_boiler_sock = None
        if self._accept_thread:
            self._accept_thread.join(timeout=3)

    def _accept_loop(self) -> None:
        conn_seq = 0
        while not self._stop_event.is_set():
            try:
                assert self._server_sock is not None
                client_sock, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            conn_seq += 1
            threading.Thread(
                target=self._handle_boiler_connection,
                args=(client_sock, addr, conn_seq),
                name=f"mqtt-relay-conn-{conn_seq}",
                daemon=True,
            ).start()

    def _register_active_socket(self, sock: socket.socket, conn_id: int, peer: str, upstream_ok: bool) -> None:
        with self._conn_lock:
            old = self._active_boiler_sock
            self._active_boiler_sock = sock
            self._active_conn_id = conn_id
            self._active_peer = peer
            self._upstream_connected = upstream_ok
            self._connected_at = time.time()
        if old is not None and old is not sock:
            try:
                old.close()
            except OSError:
                pass

    def _clear_active_socket(self, conn_id: int) -> None:
        with self._conn_lock:
            if self._active_conn_id == conn_id:
                self._active_boiler_sock = None
                self._upstream_connected = False
                self._active_peer = ""

    def _send_to_boiler(self, raw_packet: bytes) -> None:
        with self._conn_lock:
            sock = self._active_boiler_sock
        if sock is None:
            raise ConnectionError(
                f"壁挂炉尚未连接到本地 MQTT 中继（监听端口 {self.listen_port}），请检查 Padavan 转发规则。"
            )
        with self._boiler_write_lock:
            sock.sendall(raw_packet)

    def _on_boiler_publish(self, topic: str, payload: bytes) -> None:
        if topic != self.shadow_topic:
            return
        try:
            obj = json.loads(payload.decode("utf-8", errors="replace"))
            reported = obj.get("state", {}).get("reported", {})
            hex_str = reported.get("hex", "")
            if not hex_str:
                return
            decoded = decode_uplink_hex(hex_str)
            rssi = str(reported.get("RSSI", ""))
            now = time.time()
            st = BoilerState(
                device_id=self.device_id,
                device_name="小松鼠壁挂炉",
                device_sn=self.device_sn,
                online=True,
                power_on=True,
                winter_mode=decoded.winter_mode,
                heating_active=decoded.heating_active,
                burning=decoded.burning,
                dhw_active=False,
                water_temp=float(decoded.water_temp),
                target_temp=float(decoded.target_temp),
                dhw_temp=float(decoded.dhw_temp),
                dhw_target_temp=float(decoded.dhw_target_temp),
                heat_temp_min=35,
                heat_temp_max=60,
                rssi=rssi,
                raw_status_flags=(
                    f"b6={decoded.status_byte6:02X} "
                    f"b12={decoded.status_byte12:02X} "
                    f"b13={decoded.flags_byte13:02X}"
                ),
                is_fault=False,
                error_code="",
                error_msg="",
                fetched_at=now,
            )
            with self._state_lock:
                self._latest_state = st
                self._last_rx_at = now
                self._state_updated.set()
            logger.debug(
                "解码壁挂炉状态: mode=%s heating=%s water=%d℃ target=%d℃ dhw=%d/%d℃ rssi=%s hex=%s",
                "冬季" if st.winter_mode else "夏季",
                st.heating_active,
                decoded.water_temp,
                decoded.target_temp,
                decoded.dhw_temp,
                decoded.dhw_target_temp,
                rssi,
                decoded.raw_hex,
            )
        except Exception as exc:
            logger.warning("解析壁挂炉 shadow 状态失败: %s", exc)

    def _handle_boiler_connection(self, boiler_sock: socket.socket, addr: tuple, conn_id: int) -> None:
        peer = f"{addr[0]}:{addr[1]}"
        logger.info("[MQTT #%d] 收到壁挂炉连接: %s", conn_id, peer)
        boiler_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        upstream_sock: socket.socket | None = None
        candidates = [self.upstream_host, "157.148.27.91", "163.177.6.96"]
        tried: set[str] = set()
        last_exc: Exception | None = None
        for host in candidates:
            if not host or host in tried:
                continue
            tried.add(host)
            try:
                upstream_sock = socket.create_connection((host, self.upstream_port), timeout=5)
                upstream_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                upstream_sock.settimeout(None)
                logger.info("[MQTT #%d] 上游腾讯云已连通 (%s:%d)，进入双向透明透传模式", conn_id, host, self.upstream_port)
                break
            except Exception as exc:
                last_exc = exc
                upstream_sock = None
        if upstream_sock is None:
            logger.warning("[MQTT #%d] 连接上游腾讯云失败(%s)，临时切换本地离线兜底模式", conn_id, last_exc)

        self._register_active_socket(boiler_sock, conn_id, peer, upstream_ok=(upstream_sock is not None))

        if upstream_sock is None:
            self._run_offline_fallback(boiler_sock, conn_id)
            self._clear_active_socket(conn_id)
            return

        stop_pair = threading.Event()
        t_c2b = threading.Thread(
            target=self._pipe_cloud_to_boiler,
            args=(upstream_sock, boiler_sock, conn_id, stop_pair),
            daemon=True,
        )
        t_c2b.start()
        self._pipe_boiler_to_cloud(boiler_sock, upstream_sock, conn_id, stop_pair)
        stop_pair.set()
        for s in (boiler_sock, upstream_sock):
            try:
                s.close()
            except OSError:
                pass
        t_c2b.join(timeout=2)
        self._clear_active_socket(conn_id)
        logger.info("[MQTT #%d] 壁挂炉连接已关闭 (%s)", conn_id, peer)

    def _pipe_boiler_to_cloud(
        self, boiler_sock: socket.socket, cloud_sock: socket.socket, conn_id: int, stop_pair: threading.Event
    ) -> None:
        buf = bytearray()
        boiler_sock.settimeout(65.0)
        try:
            while not self._stop_event.is_set() and not stop_pair.is_set():
                try:
                    data = boiler_sock.recv(4096)
                except socket.timeout:
                    logger.warning("[MQTT #%d] 壁挂炉超过 65 秒无心跳，关闭旧连接", conn_id)
                    break
                if not data:
                    break
                buf.extend(data)
                for pkt_type, flags, body, raw in extract_mqtt_packets(buf):
                    cloud_sock.sendall(raw)
                    if pkt_type == 3:  # PUBLISH
                        parsed = parse_publish_topic_payload(flags, body)
                        if parsed:
                            self._on_boiler_publish(*parsed)
        except OSError:
            pass

    def _pipe_cloud_to_boiler(
        self, cloud_sock: socket.socket, boiler_sock: socket.socket, conn_id: int, stop_pair: threading.Event
    ) -> None:
        buf = bytearray()
        try:
            while not self._stop_event.is_set() and not stop_pair.is_set():
                data = cloud_sock.recv(4096)
                if not data:
                    break
                buf.extend(data)
                for _pkt_type, _flags, _body, raw in extract_mqtt_packets(buf):
                    with self._boiler_write_lock:
                        boiler_sock.sendall(raw)
        except OSError:
            pass
        finally:
            stop_pair.set()

    def _run_offline_fallback(self, boiler_sock: socket.socket, conn_id: int) -> None:
        """外网中断时的本地兜底模式：维持壁挂炉 MQTT 心跳，300 秒后断开重试云端透传。"""
        buf = bytearray()
        started = time.time()
        boiler_sock.settimeout(65.0)
        try:
            while not self._stop_event.is_set():
                if time.time() - started > 300:
                    logger.info("[MQTT #%d] 离线兜底满 5 分钟，主动断开尝试恢复云端透传", conn_id)
                    break
                try:
                    data = boiler_sock.recv(4096)
                except socket.timeout:
                    break
                if not data:
                    break
                buf.extend(data)
                for pkt_type, flags, body, _raw in extract_mqtt_packets(buf):
                    if pkt_type == 1:  # CONNECT -> CONNACK(0)
                        with self._boiler_write_lock:
                            boiler_sock.sendall(b"\x20\x02\x00\x00")
                    elif pkt_type == 8:  # SUBSCRIBE -> SUBACK(0)
                        pkt_id = body[:2] if len(body) >= 2 else b"\x00\x01"
                        with self._boiler_write_lock:
                            boiler_sock.sendall(b"\x90\x03" + pkt_id + b"\x00")
                    elif pkt_type == 12:  # PINGREQ -> PINGRESP
                        with self._boiler_write_lock:
                            boiler_sock.sendall(b"\xd0\x00")
                    elif pkt_type == 3:  # PUBLISH
                        parsed = parse_publish_topic_payload(flags, body)
                        if parsed:
                            self._on_boiler_publish(*parsed)
        except OSError:
            pass
        finally:
            try:
                boiler_sock.close()
            except OSError:
                pass

    def _inject_hex_command(self, hex_cmd: str) -> None:
        payload = json.dumps({"hex": hex_cmd, "updateVersion": None}, separators=(",", ":")).encode("utf-8")
        pkt = build_mqtt_publish_qos0(self.data_topic, payload)
        self._send_to_boiler(pkt)

    # ---------- 与 DevotionBoilerClient 保持一致的统一外部接口 ----------

    def token_info(self) -> dict:
        with self._conn_lock:
            connected = self._active_boiler_sock is not None
            upstream_ok = self._upstream_connected
            peer = self._active_peer
        return {
            "mode": "mqtt_relay",
            "has_token": True,
            "exp_timestamp": None,
            "remaining_sec": None,
            "expired": False,
            "relay_connected": connected,
            "upstream_connected": upstream_ok,
            "relay_peer": peer,
            "listen_port": self.listen_port,
        }

    def set_token(self, _token: str) -> dict:
        return self.token_info()

    def fetch_state(self, trigger_select: bool = True) -> BoilerState:
        with self._conn_lock:
            connected = self._active_boiler_sock is not None
        if not connected:
            raise ConnectionError(
                f"等待壁挂炉连接到本地 MQTT 中继（端口 {self.listen_port}）。"
            )

        with self._state_lock:
            fresh = self._latest_state is not None and (time.time() - self._last_rx_at) < 8.0
            cached = self._latest_state

        if trigger_select or not fresh:
            self._state_updated.clear()
            self._inject_hex_command(build_query_hex())
            self._state_updated.wait(timeout=3.0)

        with self._state_lock:
            if self._latest_state is None:
                raise TimeoutError("已向壁挂炉发送本地 MQTT 查询帧，但 3 秒内未收到状态应答。")
            return self._latest_state

    def set_heating_temperature(self, temp: int) -> bool:
        hex_cmd = build_set_temp_hex(temp)
        self._state_updated.clear()
        self._inject_hex_command(hex_cmd)
        self._state_updated.wait(timeout=2.5)
        logger.info("[本地MQTT] 已向壁挂炉注入调温帧: %d℃ (%s)", temp, hex_cmd)
        return True

    def set_winter_mode(self, winter: bool) -> bool:
        hex_cmd = build_set_winter_hex(winter)
        self._state_updated.clear()
        self._inject_hex_command(hex_cmd)
        self._state_updated.wait(timeout=2.5)
        label = "冬季（开启采暖）" if winter else "夏季（关闭采暖）"
        logger.info("[本地MQTT] 已向壁挂炉注入模式切换帧: %s (%s)", label, hex_cmd)
        return True
