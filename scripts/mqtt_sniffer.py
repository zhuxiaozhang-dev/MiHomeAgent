"""透明 MQTT 中继抓包器（纯标准库，用于解析小松鼠壁挂炉 1883 明文 MQTT 协议）。

工作方式：
1. 监听本机 0.0.0.0:18830，收到壁挂炉连接后原样透传到上游 163.177.6.96:1883；
2. 双向无损转发，微信小程序与壁挂炉均正常在线；
3. 旁路解析所有 MQTT 控制报文（CONNECT / SUBSCRIBE / PUBLISH 等），打印并保存到 .secrets/mqtt_capture.jsonl。
"""

from __future__ import annotations

import argparse
import json
import socket
import struct
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
LOG_PATH = ROOT / ".secrets" / "mqtt_capture.jsonl"

PACKET_TYPES = {
    1: "CONNECT",
    2: "CONNACK",
    3: "PUBLISH",
    4: "PUBACK",
    5: "PUBREC",
    6: "PUBREL",
    7: "PUBCOMP",
    8: "SUBSCRIBE",
    9: "SUBACK",
    10: "UNSUBSCRIBE",
    11: "UNSUBACK",
    12: "PINGREQ",
    13: "PINGRESP",
    14: "DISCONNECT",
}

log_lock = threading.Lock()


def decode_varint(buf: bytes, offset: int) -> tuple[int, int] | None:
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


def read_utf8(payload: bytes, offset: int) -> tuple[str, int]:
    if offset + 2 > len(payload):
        return "", len(payload)
    ln = struct.unpack("!H", payload[offset : offset + 2])[0]
    offset += 2
    text = payload[offset : offset + ln].decode("utf-8", errors="replace")
    return text, offset + ln


def parse_mqtt_packet(pkt_type: int, flags: int, body: bytes) -> dict:
    name = PACKET_TYPES.get(pkt_type, f"TYPE_{pkt_type}")
    info: dict = {"type": name, "flags": flags, "len": len(body)}

    try:
        if pkt_type == 1:  # CONNECT
            proto, off = read_utf8(body, 0)
            level = body[off]
            conn_flags = body[off + 1]
            keepalive = struct.unpack("!H", body[off + 2 : off + 4])[0]
            off += 4
            client_id, off = read_utf8(body, off)
            info.update(
                {
                    "proto": proto,
                    "level": level,
                    "keepalive": keepalive,
                    "client_id": client_id,
                    "connect_flags": f"0x{conn_flags:02x}",
                }
            )
            if conn_flags & 0x04:  # Will flag
                will_topic, off = read_utf8(body, off)
                will_msg, off = read_utf8(body, off)
                info["will_topic"] = will_topic
                info["will_msg"] = will_msg
            if conn_flags & 0x80:  # Username
                username, off = read_utf8(body, off)
                info["username"] = username
            if conn_flags & 0x40:  # Password
                password, off = read_utf8(body, off)
                info["password"] = password

        elif pkt_type == 2:  # CONNACK
            if len(body) >= 2:
                info["session_present"] = body[0]
                info["return_code"] = body[1]

        elif pkt_type == 3:  # PUBLISH
            qos = (flags >> 1) & 0x03
            retain = bool(flags & 0x01)
            dup = bool(flags & 0x08)
            topic, off = read_utf8(body, 0)
            pkt_id = None
            if qos > 0 and off + 2 <= len(body):
                pkt_id = struct.unpack("!H", body[off : off + 2])[0]
                off += 2
            msg_bytes = body[off:]
            info.update(
                {
                    "qos": qos,
                    "retain": retain,
                    "dup": dup,
                    "topic": topic,
                    "packet_id": pkt_id,
                    "payload_hex": msg_bytes.hex(),
                }
            )
            try:
                text = msg_bytes.decode("utf-8")
                info["payload_utf8"] = text
                try:
                    info["payload_json"] = json.loads(text)
                except Exception:
                    pass
            except UnicodeDecodeError:
                pass

        elif pkt_type == 8:  # SUBSCRIBE
            pkt_id = struct.unpack("!H", body[0:2])[0]
            off = 2
            topics = []
            while off < len(body):
                t, off = read_utf8(body, off)
                q = body[off] if off < len(body) else 0
                off += 1
                topics.append({"topic": t, "qos": q})
            info["packet_id"] = pkt_id
            info["topics"] = topics

        elif pkt_type in (4, 5, 6, 7, 9, 11):
            if len(body) >= 2:
                info["packet_id"] = struct.unpack("!H", body[0:2])[0]
            if pkt_type == 9:
                info["return_codes"] = list(body[2:])
    except Exception as exc:
        info["parse_error"] = str(exc)
        info["raw_hex"] = body.hex()

    return info


class MqttStreamParser:
    def __init__(self, direction: str, conn_id: int) -> None:
        self.direction = direction
        self.conn_id = conn_id
        self.buf = bytearray()

    def feed(self, chunk: bytes) -> None:
        self.buf.extend(chunk)
        while len(self.buf) >= 2:
            header = self.buf[0]
            pkt_type = (header >> 4) & 0x0F
            flags = header & 0x0F
            res = decode_varint(self.buf, 1)
            if res is None:
                return
            rem_len, body_start = res
            total_len = body_start + rem_len
            if len(self.buf) < total_len:
                return
            body = bytes(self.buf[body_start:total_len])
            del self.buf[:total_len]

            parsed = parse_mqtt_packet(pkt_type, flags, body)
            record = {
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                "conn_id": self.conn_id,
                "dir": self.direction,
                **parsed,
            }
            self._emit(record)

    def _emit(self, record: dict) -> None:
        with log_lock:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

            t = record["type"]
            if t in ("PINGREQ", "PINGRESP"):
                print(f"[{record['time']}] #{record['conn_id']} {record['dir']} {t}", flush=True)
            elif t == "PUBLISH":
                preview = record.get("payload_utf8") or record.get("payload_hex", "")
                print(
                    f"[{record['time']}] #{record['conn_id']} {record['dir']} PUBLISH "
                    f"qos={record.get('qos')} topic={record.get('topic')}\n"
                    f"    UTF8: {record.get('payload_utf8', '<binary>')}\n"
                    f"    HEX : {record.get('payload_hex', '')}",
                    flush=True,
                )
            else:
                brief = {k: v for k, v in record.items() if k not in ("time", "conn_id", "dir")}
                print(f"[{record['time']}] #{record['conn_id']} {record['dir']} {json.dumps(brief, ensure_ascii=False)}", flush=True)


def pipe_direction(src: socket.socket, dst: socket.socket, direction: str, conn_id: int) -> None:
    parser = MqttStreamParser(direction, conn_id)
    try:
        while True:
            data = src.recv(4096)
            if not data:
                break
            dst.sendall(data)
            try:
                parser.feed(data)
            except Exception as exc:
                print(f"[WARN] #{conn_id} {direction} 解析异常: {exc} | hex={data.hex()}", flush=True)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def handle_client(client_sock: socket.socket, addr: tuple, conn_id: int, upstream_host: str, upstream_port: int) -> None:
    print(f"\n[CONN #{conn_id}] 收到壁挂炉连接来自 {addr[0]}:{addr[1]} -> 透传至 {upstream_host}:{upstream_port}", flush=True)
    try:
        upstream = socket.create_connection((upstream_host, upstream_port), timeout=10)
    except Exception as exc:
        print(f"[ERROR #{conn_id}] 连接上游 {upstream_host}:{upstream_port} 失败: {exc}", flush=True)
        client_sock.close()
        return

    client_sock.settimeout(None)
    upstream.settimeout(None)
    t1 = threading.Thread(target=pipe_direction, args=(client_sock, upstream, "BOILER->CLOUD", conn_id), daemon=True)
    t2 = threading.Thread(target=pipe_direction, args=(upstream, client_sock, "CLOUD->BOILER", conn_id), daemon=True)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    client_sock.close()
    upstream.close()
    print(f"[CLOSE #{conn_id}] 连接已关闭 ({addr[0]}:{addr[1]})", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="透明 MQTT 中继抓包器")
    parser.add_argument("--listen-port", type=int, default=18830)
    parser.add_argument("--upstream-host", default="163.177.6.96")
    parser.add_argument("--upstream-port", type=int, default=1883)
    args = parser.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", args.listen_port))
    srv.listen(16)
    print(f"[READY] 透明 MQTT 中继抓包器已启动: 0.0.0.0:{args.listen_port} -> {args.upstream_host}:{args.upstream_port}", flush=True)
    print(f"[LOG  ] 抓取报文将实时保存到: {LOG_PATH}", flush=True)

    conn_id = 0
    try:
        while True:
            client, addr = srv.accept()
            conn_id += 1
            threading.Thread(
                target=handle_client,
                args=(client, addr, conn_id, args.upstream_host, args.upstream_port),
                daemon=True,
            ).start()
    except KeyboardInterrupt:
        print("\n[EXIT] 已停止中继抓包器。")
    finally:
        srv.close()


if __name__ == "__main__":
    main()
