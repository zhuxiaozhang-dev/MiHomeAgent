"""验证壁挂炉 28 字节协议编解码、CRC-8 及 MQTT 帧打包（覆盖全部 14 组实机抓包帧）。"""

import unittest

from app.boiler_protocol import (
    build_query_hex,
    build_set_temp_hex,
    build_set_winter_hex,
    decode_uplink_hex,
    verify_frame,
)
from app.mqtt_relay_boiler import (
    build_mqtt_publish_qos0,
    extract_mqtt_packets,
    parse_publish_topic_payload,
)


class TestBoilerProtocol(unittest.TestCase):
    def test_downlink_frames_match_real_capture(self) -> None:
        self.assertEqual(
            build_query_hex(),
            "55AA0001041500000000000000000000000000000000000000000004",
        )
        self.assertEqual(
            build_set_temp_hex(46),
            "55AA00010315222E0000000000000000000000000000000000000071",
        )
        self.assertEqual(
            build_set_temp_hex(47),
            "55AA00010315222F000000000000000000000000000000000000005D",
        )
        self.assertEqual(
            build_set_temp_hex(48),
            "55AA0001031522300000000000000000000000000000000000000030",
        )
        self.assertEqual(
            build_set_winter_hex(False),  # 夏季模式
            "55AA00010315190000000000000000000000000000000000000000B0",
        )
        self.assertEqual(
            build_set_winter_hex(True),  # 冬季模式
            "55AA000103151A0000000000000000000000000000000000000000FB",
        )

    def test_temp_clamping(self) -> None:
        # 强制夹逼在 40~50℃
        self.assertEqual(build_set_temp_hex(35), build_set_temp_hex(40))
        self.assertEqual(build_set_temp_hex(60), build_set_temp_hex(50))

    def test_uplink_frames_decode_real_capture(self) -> None:
        # 1) 冬季、采暖中、正在燃烧、目标46、出水46、卫浴50/52
        f1 = decode_uplink_hex("55AA0100042113042E2E01005E0382003200303400000000000001C7")
        self.assertTrue(f1.winter_mode)
        self.assertTrue(f1.heating_active)
        self.assertTrue(f1.burning)
        self.assertEqual(f1.target_temp, 46)
        self.assertEqual(f1.water_temp, 46)
        self.assertEqual(f1.dhw_temp, 50)
        self.assertEqual(f1.dhw_target_temp, 52)

        # 2) 目标改为48、出水46、仍在燃烧
        f2 = decode_uplink_hex("55AA010003211304302E01005E0382003200303400000000000001FA")
        self.assertEqual(f2.target_temp, 48)
        self.assertEqual(f2.water_temp, 46)
        self.assertTrue(f2.winter_mode)
        self.assertTrue(f2.burning)

        # 3) 切夏季后应答：0.3s 尚未熄火(b12=5E,b6=13) -> 5s 熄火(b12=56,b6=10)
        f3 = decode_uplink_hex("55AA0100032113042E2F01005E23820032003034000000000000013F")
        self.assertFalse(f3.winter_mode)
        self.assertTrue(f3.burning)
        f4 = decode_uplink_hex("55AA0100042110042E2F01005632820032003034000000000000017E")
        self.assertFalse(f4.winter_mode)
        self.assertFalse(f4.heating_active)
        self.assertFalse(f4.burning)

        # 4) 切回冬季后应答：仅水泵循环尚未点火（b6=10, b12=52, b13=01，出水降至36℃）
        f5 = decode_uplink_hex("55AA0100032110042E2F0100521082003200303400000000000001BB")
        self.assertTrue(f5.winter_mode)
        self.assertFalse(f5.burning)
        f6 = decode_uplink_hex("55AA0100042110042E2401005201820032003034000000000000012B")
        self.assertTrue(f6.winter_mode)
        self.assertTrue(f6.heating_active)
        self.assertFalse(f6.burning)
        self.assertEqual(f6.water_temp, 36)

    def test_corrupted_crc_rejected(self) -> None:
        self.assertFalse(verify_frame(bytes.fromhex("55AA0100042110042E2401005201820032003034000000000000012C")))

    def test_mqtt_publish_roundtrip(self) -> None:
        topic = "WGE6O70WRE/sd-00000000/data"
        payload = b'{"hex":"55AA0001041500000000000000000000000000000000000000000004","updateVersion":null}'
        raw = build_mqtt_publish_qos0(topic, payload)
        # 模拟粘包 + 半包流式解析
        buf = bytearray(raw[:10])
        self.assertEqual(extract_mqtt_packets(buf), [])
        buf.extend(raw[10:] + raw)
        pkts = extract_mqtt_packets(buf)
        self.assertEqual(len(pkts), 2)
        self.assertEqual(len(buf), 0)
        for pkt_type, flags, body, _ in pkts:
            self.assertEqual(pkt_type, 3)
            t, p = parse_publish_topic_payload(flags, body)
            self.assertEqual(t, topic)
            self.assertEqual(p, payload)


if __name__ == "__main__":
    unittest.main()
