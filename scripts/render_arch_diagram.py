"""绘制 MiHomeAgent 高清暗色工程风系统架构图 (2400x1540 PNG)。"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT_PNG = ROOT / "docs" / "architecture.png"

W, H = 2400, 1540

FONT_ZH_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"
FONT_ZH_REG = r"C:\Windows\Fonts\msyh.ttc"
FONT_MONO_BOLD = r"C:\Windows\Fonts\consolab.ttf"
FONT_MONO_REG = r"C:\Windows\Fonts\consola.ttf"


def load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def is_ascii(s: str) -> bool:
    return all(ord(c) < 128 for c in s)


BG = (11, 17, 32)
GRID_DOT = (28, 39, 58)
CARD_BG = (18, 27, 46)
SUBCARD_BG = (13, 21, 37)
ZONE_BG = (15, 23, 42)
BORDER_DEFAULT = (51, 65, 85)

TEXT_PRIMARY = (241, 245, 249)
TEXT_SECONDARY = (148, 163, 184)

BLUE = (56, 189, 248)
BLUE_BG = (14, 42, 68)
AMBER = (245, 158, 11)
AMBER_BG = (55, 36, 14)
EMERALD = (34, 197, 94)
EMERALD_BG = (14, 48, 32)
ORANGE = (251, 146, 60)
ORANGE_BG = (60, 29, 14)
PURPLE = (167, 139, 250)
PURPLE_BG = (39, 27, 68)
CYAN = (34, 211, 238)


def draw_dot_grid(draw: ImageDraw.ImageDraw) -> None:
    step = 36
    for x in range(24, W, step):
        for y in range(24, H, step):
            draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill=GRID_DOT)


def draw_card(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    fill=CARD_BG,
    outline=BORDER_DEFAULT,
    radius: int = 18,
    width: int = 2,
    header_bar: tuple[str, tuple[int, int, int]] | None = None,
) -> None:
    x1, y1, x2, y2 = box
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)
    if header_bar:
        title, color = header_bar
        draw.rounded_rectangle((x1 + 1, y1 + 1, x2 - 1, y1 + 48), radius=radius - 1, fill=color)
        draw.rectangle((x1 + 1, y1 + 26, x2 - 1, y1 + 48), fill=color)
        f_hdr = load_font(FONT_ZH_BOLD, 21)
        draw.text((x1 + 18, y1 + 10), title, font=f_hdr, fill=TEXT_PRIMARY)


def draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    fg: tuple[int, int, int],
    bg: tuple[int, int, int],
    font_size: int = 17,
    mono: bool = False,
) -> int:
    use_mono = mono and is_ascii(text)
    font = load_font(FONT_MONO_BOLD if use_mono else FONT_ZH_BOLD, font_size)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 14, 7
    box = (x, y, x + tw + pad_x * 2, y + th + pad_y * 2)
    draw.rounded_rectangle(box, radius=14, fill=bg, outline=fg, width=2)
    draw.text((x + pad_x, y + pad_y - 2), text, font=font, fill=fg)
    return box[2]


def draw_arrow(
    draw: ImageDraw.ImageDraw,
    points: list[tuple[int, int]],
    color: tuple[int, int, int],
    width: int = 4,
    label: str | None = None,
    label_center: tuple[int, int] | None = None,
    label_size: int = 16,
    bidirectional: bool = False,
    dashed: bool = False,
) -> None:
    for i in range(len(points) - 1):
        p1, p2 = points[i], points[i + 1]
        if not dashed:
            draw.line([p1, p2], fill=color, width=width)
        else:
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            dist = math.hypot(dx, dy)
            seg = 14
            n = max(1, int(dist / seg))
            for k in range(0, n, 2):
                t0 = k / n
                t1 = min(1.0, (k + 1) / n)
                sx = p1[0] + dx * t0
                sy = p1[1] + dy * t0
                ex = p1[0] + dx * t1
                ey = p1[1] + dy * t1
                draw.line([(sx, sy), (ex, ey)], fill=color, width=width)

    def _head(tail: tuple[int, int], tip: tuple[int, int]) -> None:
        ang = math.atan2(tip[1] - tail[1], tip[0] - tail[0])
        size = 14
        a1 = ang + math.pi * 0.82
        a2 = ang - math.pi * 0.82
        p_a = (tip[0] + size * math.cos(a1), tip[1] + size * math.sin(a1))
        p_b = (tip[0] + size * math.cos(a2), tip[1] + size * math.sin(a2))
        draw.polygon([tip, p_a, p_b], fill=color)

    _head(points[-2], points[-1])
    if bidirectional:
        _head(points[1], points[0])

    if label and label_center:
        font = load_font(FONT_ZH_BOLD, label_size)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        cx, cy = label_center
        lx = int(cx - tw / 2)
        ly = int(cy - th / 2)
        draw.rounded_rectangle(
            (lx - 10, ly - 5, lx + tw + 10, ly + th + 6),
            radius=8,
            fill=(11, 17, 32),
            outline=color,
            width=2,
        )
        draw.text((lx, ly - 2), label, font=font, fill=color)


def draw_lines(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    lines: list[tuple[str, tuple[int, int, int], bool]],
    size: int = 18,
    line_h: int = 30,
    div_width: int = 0,
) -> None:
    f_reg = load_font(FONT_ZH_REG, size)
    f_mono = load_font(FONT_MONO_REG, size - 1)
    for idx, (txt, col, prefer_mono) in enumerate(lines):
        cy = y + idx * line_h
        if txt == "---":
            if div_width > 0:
                draw.line([(x, cy + line_h // 2), (x + div_width, cy + line_h // 2)], fill=BORDER_DEFAULT, width=1)
            continue
        use_mono = prefer_mono and is_ascii(txt)
        draw.text((x, cy), txt, font=(f_mono if use_mono else f_reg), fill=col)


def main() -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    draw_dot_grid(draw)

    # ===== 顶部标题栏 (y: 0..128) =====
    draw.rectangle((0, 0, W, 128), fill=(15, 23, 42))
    draw.line([(0, 128), (W, 128)], fill=(51, 65, 85), width=2)

    f_title = load_font(FONT_ZH_BOLD, 38)
    f_sub = load_font(FONT_ZH_REG, 21)
    draw.text((48, 22), "MiHomeAgent · 全屋地暖 × 燃气壁挂炉 本地透明中继系统架构", font=f_title, fill=TEXT_PRIMARY)
    draw.text(
        (48, 78),
        "零拆机 · 永久免微信 Token · Netfilter DNAT + Hairpin NAT · 28B 串口帧 CRC-8(0x07) 逆向 · 7×24 群晖 Docker 自治",
        font=f_sub,
        fill=TEXT_SECONDARY,
    )

    px = 1650
    px = draw_pill(draw, px, 24, "Padavan iptables", AMBER, AMBER_BG, 16, mono=True) + 12
    px = draw_pill(draw, px, 24, "Transparent MQTT", ORANGE, ORANGE_BG, 16, mono=True) + 12
    draw_pill(draw, px, 24, "CRC-8 (0x07)", EMERALD, EMERALD_BG, 16, mono=True)
    draw_pill(draw, 1650, 70, "MIoT Batch Spec", BLUE, BLUE_BG, 16, mono=True)
    draw_pill(draw, 1838, 70, "Packet-Boundary Inject", PURPLE, PURPLE_BG, 16, mono=True)
    draw_pill(draw, 2104, 70, "Synology Docker", CYAN, BLUE_BG, 16, mono=True)

    # 预留顶部走廊 y=130..192 给 "小米音箱 Pro -> 小米 MIoT 云端" 虚线走线，绝不压任何标题！
    ZONE_TOP = 196
    ZONE_BOT = 1352
    f_zone = load_font(FONT_ZH_BOLD, 20)

    # ===== 四大区域外框 =====
    # Zone 1: x=40..548
    draw_card(draw, (40, ZONE_TOP, 548, ZONE_BOT), fill=ZONE_BG, outline=(51, 65, 85), radius=20, width=2)
    draw.text((62, ZONE_TOP + 14), "① 家庭感知与执行终端 (192.168.50.0/24)", font=f_zone, fill=BLUE)

    # Zone 2: x=626..1074 (左侧留足 78px 走廊放箭头与标签)
    draw_card(draw, (626, 608, 1074, ZONE_BOT), fill=ZONE_BG, outline=(120, 82, 24), radius=20, width=2)
    draw.text((648, 624), "② 网关透明劫持层 (Padavan)", font=f_zone, fill=AMBER)

    # Zone 3: x=1156..1846 (左右各留 82px / 88px 宽走廊放箭头与标签)
    draw_card(draw, (1156, ZONE_TOP, 1846, ZONE_BOT), fill=(13, 27, 36), outline=(22, 128, 66), radius=20, width=3)
    draw.text((1178, ZONE_TOP + 14), "③ 控制中枢 · 群晖 NAS Docker (192.168.50.10)", font=f_zone, fill=EMERALD)

    # Zone 4: x=1934..2360
    draw_card(draw, (1934, ZONE_TOP, 2360, ZONE_BOT), fill=ZONE_BG, outline=(91, 68, 150), radius=20, width=2)
    draw.text((1956, ZONE_TOP + 14), "④ 云端与原厂生态 (无损保留)", font=f_zone, fill=PURPLE)

    # ===== Zone 1 内部卡片 =====
    # 1A: 6 屋地暖温控器
    draw_card(
        draw,
        (62, 254, 526, 544),
        outline=BLUE,
        header_bar=("6 屋米家地暖温控器 (scdvb.airrtc.sc8601)", BLUE_BG),
    )
    draw_lines(
        draw,
        80,
        314,
        [
            ("房间：客厅 / 餐厅书房 / 一楼南北 / 二楼南北", TEXT_PRIMARY, False),
            ("直读 MIoT Spec 核心属性：", TEXT_SECONDARY, False),
            ("  • siid=2, piid=1  开关状态 (on)", CYAN, False),
            ("  • siid=3, piid=1  当前室温 (temperature)", CYAN, False),
            ("  • siid=2, piid=3  设定温度 (target-temp)", CYAN, False),
            ("  • siid=5, piid=1  真实阀门开合 (0=关 / 1=开)", EMERALD, False),
            ("直读热电阀通断，彻底避免温控回差误判", TEXT_SECONDARY, False),
        ],
        size=17,
        line_h=30,
    )

    # 1B: 小米音箱 Pro
    draw_card(
        draw,
        (62, 612, 526, 774),
        outline=(71, 140, 190),
        header_bar=("小米音箱 Pro (Bluetooth Mesh 网关)", (20, 38, 60)),
    )
    draw_lines(
        draw,
        80,
        672,
        [
            ("型号：xiaomi.wifispeaker.l17a", TEXT_SECONDARY, False),
            ("汇聚 6 个 BLE Mesh 温控器实时状态", TEXT_PRIMARY, False),
            ("经加密 TLS 通道同步至小米 MIoT 云端", TEXT_SECONDARY, False),
        ],
        size=17,
        line_h=30,
    )
    draw_arrow(draw, [(294, 544), (294, 612)], BLUE, width=4, label="BLE Mesh", label_center=(366, 578))

    # 1C: 小松鼠燃气壁挂炉
    draw_card(
        draw,
        (62, 846, 526, 1324),
        outline=ORANGE,
        header_bar=("小松鼠燃气壁挂炉 (192.168.50.134)", ORANGE_BG),
    )
    draw_lines(
        draw,
        80,
        906,
        [
            ("Wi-Fi 模组：联盛德 W800 (CRM800_XXXX)", TEXT_PRIMARY, False),
            ("原生通信：明文 MQTT v3.1 (TCP 1883)", ORANGE, False),
            ("设备标识：WGE6O70WRE / sd-00000000", TEXT_SECONDARY, False),
            ("---", BORDER_DEFAULT, False),
            ("已逆向 28B 二进制串口帧 + CRC-8(0x07)：", TEXT_PRIMARY, False),
            ("  调温指令: 55AA00010315 22 <T> .. CRC8", ORANGE, False),
            ("  夏/冬切换: 55AA00010315 19/1A .. CRC8", ORANGE, False),
            ("  状态解码: b8=目标 b9=出水 b13.bit5=夏/冬", EMERALD, False),
            ("  燃烧监测: b12.bit3 & b6.bit0..1 = 燃烧中", (253, 186, 116), False),
            ("---", BORDER_DEFAULT, False),
            ("痛点终结：全关自动停泵 / 多屋动态提温", TEXT_SECONDARY, False),
            ("零硬件拆机，删规则 1 秒无损还原原厂", TEXT_SECONDARY, False),
        ],
        size=16,
        line_h=32,
        div_width=428,
    )

    # ===== Zone 2 内部卡片（Padavan 路由器）=====
    draw_card(
        draw,
        (648, 670, 1052, 1012),
        outline=AMBER,
        header_bar=("iptables Netfilter 透明流量重定向", AMBER_BG),
    )
    draw_lines(
        draw,
        666,
        730,
        [
            ("网关：192.168.50.1 (Newifi Padavan)", TEXT_PRIMARY, False),
            ("静态 DHCP：固定 .134 壁挂炉 & .10 群晖", TEXT_SECONDARY, False),
            ("---", BORDER_DEFAULT, False),
            ("① PREROUTING DNAT (不写死云端 IP)：", AMBER, False),
            ("  -s .134 --dport 1883 -> .10:18830", TEXT_PRIMARY, True),
            ("  (免疫腾讯云 DNS 多节点 IP 动态轮换)", TEXT_SECONDARY, False),
            ("② POSTROUTING Hairpin NAT：", AMBER, False),
            ("  -s .134 -d .10 --dport 18830", TEXT_PRIMARY, True),
            ("  -> MASQUERADE (防止同网段非对称断连)", TEXT_SECONDARY, False),
        ],
        size=16,
        line_h=30,
        div_width=366,
    )

    draw_card(
        draw,
        (648, 1044, 1052, 1324),
        outline=(100, 116, 139),
        header_bar=("架构取舍 · 为何透明中继而非直连", (30, 41, 59)),
    )
    draw_lines(
        draw,
        666,
        1104,
        [
            ("• 腾讯云 IoT Hub 强制单 client_id 在线，", TEXT_PRIMARY, False),
            ("  第二客户端直连会把壁挂炉踢下线", TEXT_SECONDARY, False),
            ("• 小程序 JWT 仅 12h 过期且绑定 wx.login", TEXT_PRIMARY, False),
            ("• 透明中继仅转发 1 台设备几十 B/s 心跳，", EMERALD, False),
            ("  彻底摆脱 Token 且 100% 保留原厂小程序", EMERALD, False),
            ("• 写入防火墙持久化脚本，路由器重启不丢", TEXT_SECONDARY, False),
        ],
        size=16,
        line_h=33,
    )

    # ===== Zone 3 内部卡片（群晖 NAS Docker）=====
    # 3A: MijiaThermostatClient
    draw_card(
        draw,
        (1178, 254, 1824, 444),
        fill=SUBCARD_BG,
        outline=CYAN,
        header_bar=("MijiaThermostatClient (米家批量采集)", (14, 46, 58)),
    )
    draw_lines(
        draw,
        1198,
        314,
        [
            ("• 批量 API (chunks of 20) 1 秒读完 6 屋 × 5 核心属性", TEXT_PRIMARY, False),
            ("• 本地保存 .secrets/mijia_auth.json，passToken 自动续期", TEXT_SECONDARY, False),
            ("• 全局 15s HTTP 超时补丁：路由器重启 15 秒内自愈不卡死", CYAN, False),
        ],
        size=17,
        line_h=36,
    )

    # 3B: HeatingController 状态机
    draw_card(
        draw,
        (1178, 476, 1824, 814),
        fill=SUBCARD_BG,
        outline=EMERALD,
        header_bar=("HeatingController (联动控制状态机 · 30s 周期)", EMERALD_BG),
    )
    draw_lines(
        draw,
        1198,
        536,
        [
            ("① 全关停泵防抖 (120s)：6 屋全关阀 → 切夏季模式停采暖泵", EMERALD, False),
            ("② 开阀启动防抖 (300s)：等电热执行器石蜡开阀后再点火", EMERALD, False),
            ("③ 三档动态水温 (硬限 40~50℃)：1屋 42℃ / 2屋 45℃ / 3+屋 48℃", TEXT_PRIMARY, False),
            ("④ 硬件保护：10min 模式切换冷却 + 3min 调温冷却 + 卫浴优先", TEXT_SECONDARY, False),
            ("⑤ 安全兜底：温控器离线/异常一律 HOLD，绝不误停炉", TEXT_SECONDARY, False),
            ("⑥ 并发架构：_poll_lock 与 _state_lock 分离，API 永远毫秒级", CYAN, False),
            ("⑦ 配置持久化：config.json 单文件挂载原地安全写回", TEXT_SECONDARY, False),
        ],
        size=17,
        line_h=36,
    )

    # 3C: MqttRelayBoilerClient (:18830)
    draw_card(
        draw,
        (1178, 846, 1824, 1118),
        fill=SUBCARD_BG,
        outline=ORANGE,
        header_bar=("MqttRelayBoilerClient (透明 MQTT 中继 :18830)", ORANGE_BG),
    )
    draw_lines(
        draw,
        1198,
        906,
        [
            ("• 帧级流解析：加锁按完整 MQTT Packet 注入，绝不粘包错位", ORANGE, False),
            ("• 旁路实时解码 $shadow/operation/... 提取水温与燃烧火焰位", TEXT_PRIMARY, False),
            ("• 上游直连 WGE6O70WRE.iotcloud.tencentdevices.com + IP 容灾", TEXT_SECONDARY, False),
            ("• 断网本地兜底：外网中断时本地应答 CONNACK/SUBACK/PINGRESP", EMERALD, False),
            ("• 恢复联网自动切回云端透传，兼顾本地自治与小程序同步", TEXT_SECONDARY, False),
        ],
        size=17,
        line_h=36,
    )

    # 3D: Web 控制台 (:8099)
    draw_card(
        draw,
        (1178, 1148, 1824, 1324),
        fill=SUBCARD_BG,
        outline=BLUE,
        header_bar=("Web 控制台 (http://192.168.50.10:8099 · 零构建)", BLUE_BG),
    )
    draw_lines(
        draw,
        1198,
        1208,
        [
            ("• 手机/PC 局域网直开：6 屋阀门 + 出水温度 + [燃烧状态] 实时监控", TEXT_PRIMARY, False),
            ("• 三档水温 / 防抖时长 / 手动锁温 / 模拟运行 网页热修改生效", TEXT_SECONDARY, False),
            ("• Docker 挂载 ./app & ./main.py，覆盖代码 3 秒重启热更新", BLUE, False),
        ],
        size=17,
        line_h=33,
    )

    # ===== Zone 4 内部卡片（云端与原厂生态）=====
    # 4A: 小米 MIoT 云端
    draw_card(
        draw,
        (1956, 254, 2338, 496),
        outline=BLUE,
        header_bar=("小米 MIoT 云端", BLUE_BG),
    )
    draw_lines(
        draw,
        1974,
        314,
        [
            ("api.mijia.tech", BLUE, True),
            ("• 接收音箱 Pro 加密上报的", TEXT_PRIMARY, False),
            ("  6 屋 BLE Mesh 实时属性", TEXT_PRIMARY, False),
            ("• 供 Docker 每 30s 批量", TEXT_SECONDARY, False),
            ("  拉取阀门开合与室温", TEXT_SECONDARY, False),
        ],
        size=17,
        line_h=33,
    )

    # 4B: 腾讯云 IoT Hub
    draw_card(
        draw,
        (1956, 760, 2338, 1034),
        outline=PURPLE,
        header_bar=("腾讯云 IoT Hub (TCP 1883)", PURPLE_BG),
    )
    draw_lines(
        draw,
        1974,
        820,
        [
            ("WGE6O70WRE.iotcloud...", PURPLE, True),
            ("广州多节点动态 IP：", TEXT_SECONDARY, False),
            ("163.177.6.96 / 157.148.27.91", TEXT_PRIMARY, True),
            ("• 接收中继原样透传流量", TEXT_SECONDARY, False),
            ("• 中继注入控制帧后的应答", TEXT_SECONDARY, False),
            ("  自动同步至云端 Shadow", EMERALD, False),
        ],
        size=16,
        line_h=32,
    )

    # 4C: 迪森智慧家庭小程序
    draw_card(
        draw,
        (1956, 1106, 2338, 1324),
        outline=EMERALD,
        header_bar=("「迪森智慧家庭」小程序", EMERALD_BG),
    )
    draw_lines(
        draw,
        1974,
        1166,
        [
            ("dszk.devotiongroup.com", EMERALD, True),
            ("• 100% 保留原厂远程体验", TEXT_PRIMARY, False),
            ("• 本地调温 / 切模式秒同步", TEXT_SECONDARY, False),
            ("• 外出应急随时可查看控温", TEXT_SECONDARY, False),
        ],
        size=17,
        line_h=33,
    )

    # ===== 连接箭头（全部正交走线，标签零重叠！）=====
    # 1. 小米音箱 Pro -> 小米 MIoT 云端（经顶部专属走廊 y=162，绝不穿过 Zone 3！）
    draw_arrow(
        draw,
        [(526, 690), (586, 690), (586, 162), (2147, 162), (2147, 254)],
        BLUE,
        width=4,
        label="TLS 加密上报 (BLE Mesh -> 小米云端)",
        label_center=(1340, 162),
        label_size=16,
        dashed=True,
    )

    # 2. 小米 MIoT 云端 <-> Docker MijiaThermostatClient
    draw_arrow(
        draw,
        [(1956, 368), (1824, 368)],
        CYAN,
        width=4,
        label="30s 批量拉取",
        label_center=(1890, 330),
        label_size=15,
        bidirectional=True,
    )

    # 3. 壁挂炉 <-> Padavan DNAT（正交折线）
    draw_arrow(
        draw,
        [(526, 940), (586, 940), (586, 840), (648, 840)],
        ORANGE,
        width=5,
        label="TCP :1883",
        label_center=(586, 890),
        label_size=15,
        bidirectional=True,
    )

    # 4. Padavan DNAT <-> Docker MqttRelayBoilerClient (:18830)
    draw_arrow(
        draw,
        [(1052, 840), (1115, 840), (1115, 976), (1178, 976)],
        AMBER,
        width=5,
        label="DNAT :18830",
        label_center=(1115, 908),
        label_size=15,
        bidirectional=True,
    )

    # 5. Docker 内部垂直连线
    draw_arrow(draw, [(1501, 444), (1501, 476)], CYAN, width=4)
    draw_arrow(draw, [(1501, 814), (1501, 846)], EMERALD, width=4, bidirectional=True)
    draw_arrow(draw, [(1501, 1118), (1501, 1148)], BLUE, width=4, bidirectional=True)

    # 6. Docker MqttRelay <-> 腾讯云 IoT Hub
    draw_arrow(
        draw,
        [(1824, 932), (1956, 932)],
        PURPLE,
        width=5,
        label="透明透传 :1883",
        label_center=(1890, 894),
        label_size=15,
        bidirectional=True,
    )

    # 7. 腾讯云 IoT Hub <-> 迪森小程序
    draw_arrow(
        draw,
        [(2147, 1034), (2147, 1106)],
        EMERALD,
        width=4,
        label="状态实时同步",
        label_center=(2226, 1070),
        label_size=15,
        bidirectional=True,
    )

    # ===== 底部 4 个工程亮点 KPI 条 (y: 1380..1506) =====
    highlights = [
        ("协议全逆向", "28B 二进制串口帧 · CRC-8(0x07) 14/14 实机校验 · 火焰燃烧位解码", ORANGE, ORANGE_BG),
        ("永久免 Token", "透明 MQTT 报文边界注入 · 告别 12h 微信登录 · 小程序 100% 同步", EMERALD, EMERALD_BG),
        ("物理级防抖", "300s 匹配热电阀石蜡开阀 · 120s 全关停泵 · 42/45/48℃ 三档控温", BLUE, BLUE_BG),
        ("7×24 高可用", "断网本地离线兜底 · 15s 超时防挂锁 · 锁分离架构 · 群晖零 SSH 热更", PURPLE, PURPLE_BG),
    ]
    bar_y1, bar_y2 = 1380, 1508
    card_w = (W - 80 - 3 * 22) // 4
    f_hl_t = load_font(FONT_ZH_BOLD, 21)
    f_hl_d = load_font(FONT_ZH_REG, 16)
    for i, (t, d, col, bg) in enumerate(highlights):
        x1 = 40 + i * (card_w + 22)
        x2 = x1 + card_w
        draw.rounded_rectangle((x1, bar_y1, x2, bar_y2), radius=16, fill=bg, outline=col, width=2)
        draw.text((x1 + 20, bar_y1 + 16), t, font=f_hl_t, fill=col)
        parts = d.split(" · ")
        l1 = " · ".join(parts[:2])
        l2 = " · ".join(parts[2:])
        draw.text((x1 + 20, bar_y1 + 54), l1, font=f_hl_d, fill=TEXT_PRIMARY)
        if l2:
            draw.text((x1 + 20, bar_y1 + 84), l2, font=f_hl_d, fill=TEXT_SECONDARY)

    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT_PNG, format="PNG", optimize=True)
    print(f"SAVED: {OUT_PNG} ({W}x{H})")


if __name__ == "__main__":
    main()
