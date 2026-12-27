"""小松鼠壁挂炉 28 字节串口帧协议编解码器（基于实机抓包 14/14 帧验证）。

帧格式（28 字节 = 56 位十六进制）：
- 下行（主机 -> 壁挂炉）:
    [0..1]  55 AA
    [2..3]  00 01
    [4]     04=状态查询, 03=控制指令
    [5]     15 (数据区长度 21 字节)
    [6..26] 数据区：
            - 查询状态: 全 00
            - 设采暖水温 T(℃): byte[6]=0x22, byte[7]=T
            - 切夏季模式(停采暖泵): byte[6]=0x19
            - 切冬季模式(开采暖):   byte[6]=0x1A
    [27]    CRC-8 (poly=0x07, init=0x00, refin=False, refout=False, xorout=0x00)

- 上行（壁挂炉 -> 主机）:
    [0..1]  55 AA
    [2..3]  01 00
    [4]     04=查询应答, 03=控制应答
    [5]     21
    [6]     燃烧/工况状态字（实测燃烧时 0x13，停火/待机时 0x10）
    [8]     采暖设定温度 (℃)
    [9]     当前采暖出水温度 (℃)
    [12]    执行器/火焰状态位（实测燃烧 0x5E -> 停火5s 0x56 [bit3熄灭] -> 停泵 0x52 [bit2熄灭]）
    [13]    模式与运行标志: bit5(0x20)=1 夏季 / 0 冬季；bit1(0x02)=风机/燃烧相关；bit0(0x01)=1 采暖运行中
    [16]    生活热水当前水温 (℃)
    [19]    生活热水目标水温 (℃)
    [27]    CRC-8 (同上)
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import TEMP_MAX_ALLOWED, TEMP_MIN_ALLOWED

FRAME_LEN = 28


def crc8_smbus(data: bytes) -> int:
    """标准 CRC-8 (poly=0x07, init=0x00, no reflect, xorout=0x00)。"""
    crc = 0x00
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


def verify_frame(frame: bytes) -> bool:
    if len(frame) != FRAME_LEN:
        return False
    if frame[0] != 0x55 or frame[1] != 0xAA:
        return False
    return crc8_smbus(frame[:-1]) == frame[-1]


def build_downlink_frame(frame_type: int, payload: bytes = b"") -> bytes:
    """构造 28 字节下行帧并自动计算末尾 CRC-8。"""
    if len(payload) > 21:
        raise ValueError(f"下行数据区不能超过 21 字节，当前 {len(payload)}")
    body = bytearray(27)
    body[0] = 0x55
    body[1] = 0xAA
    body[2] = 0x00
    body[3] = 0x01
    body[4] = frame_type & 0xFF
    body[5] = 0x15
    body[6 : 6 + len(payload)] = payload
    checksum = crc8_smbus(bytes(body))
    return bytes(body) + bytes([checksum])


def build_query_hex() -> str:
    return build_downlink_frame(0x04).hex().upper()


def build_set_temp_hex(temp: int) -> str:
    safe_temp = max(TEMP_MIN_ALLOWED, min(TEMP_MAX_ALLOWED, int(temp)))
    return build_downlink_frame(0x03, bytes([0x22, safe_temp])).hex().upper()


def build_set_winter_hex(winter: bool) -> str:
    cmd = 0x1A if winter else 0x19
    return build_downlink_frame(0x03, bytes([cmd])).hex().upper()


@dataclass
class DecodedBoilerFrame:
    target_temp: int
    water_temp: int
    winter_mode: bool
    heating_active: bool
    burning: bool
    dhw_temp: int
    dhw_target_temp: int
    status_byte6: int
    status_byte12: int
    flags_byte13: int
    raw_hex: str


def decode_uplink_hex(hex_str: str) -> DecodedBoilerFrame:
    cleaned = hex_str.strip()
    frame = bytes.fromhex(cleaned)
    if not verify_frame(frame):
        raise ValueError(f"壁挂炉上行帧校验失败: {cleaned}")
    if frame[2] != 0x01 or frame[3] != 0x00:
        raise ValueError(f"非壁挂炉上行方向帧: {cleaned}")

    b6 = frame[6]
    b12 = frame[12]
    flags = frame[13]
    is_summer = bool(flags & 0x20)
    heating_active = bool(flags & 0x01)
    # 实机停火时序验证：燃烧时 b12=0x5E(bit3=1) 且 b6=0x13(bit0..1=3)；
    # 切夏季停火 5 秒后 b12 bit3 与 b6 bit0..1 同步归零（水泵纯循环未点火时两者亦为 0）。
    burning = bool((b12 & 0x08) or (b6 & 0x03))
    return DecodedBoilerFrame(
        target_temp=frame[8],
        water_temp=frame[9],
        winter_mode=(not is_summer),
        heating_active=heating_active,
        burning=burning,
        dhw_temp=frame[16],
        dhw_target_temp=frame[19],
        status_byte6=b6,
        status_byte12=b12,
        flags_byte13=flags,
        raw_hex=frame.hex().upper(),
    )
