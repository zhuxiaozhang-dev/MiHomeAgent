# MiHomeAgent — 米家地暖温控器 × 小松鼠壁挂炉本地智能联动

基于纯 Python + Docker，运行在群晖 NAS（`192.168.50.10`），实现全屋 6 间地暖温控器阀门状态与小松鼠燃气壁挂炉的 7×24 小时自动联动控制。

## 系统架构图

![MiHomeAgent 系统架构图](docs/architecture.png)

## 核心能力与架构

1. **米家地暖温控器采集（免抓包、自动续期）**
   - 通过 `mijiaAPI` 批量读取家中全部 6 个 `scdvb.airrtc.sc8601` 蓝牙 Mesh 地暖温控器的开关（`2/1`）、当前室温（`3/1`）、设定温度（`2/3`）和**真实阀门开合状态（`5/1`）**。
   - 凭证保存于 `.secrets/mijia_auth.json`，内置 `passToken` 自动刷新，无需重复扫码。
2. **小松鼠壁挂炉控制（本地透明 MQTT 中继，永久免微信 Token）**
   - 壁挂炉（`192.168.50.134`，联盛德 W800 模组 `CRM800_XXXX`）原生通过明文 MQTT（TCP `1883`）连接腾讯云 IoT Hub（`WGE6O70WRE.iotcloud.tencentdevices.com`）。
   - `MiHomeAgent` 内置透明 MQTT 中继（监听 `0.0.0.0:18830`），配合 Padavan 路由器的 2 条 `iptables` 转发规则，实现：
     - **永久免 12 小时微信小程序 Token**：直接按完整 MQTT 报文边界向壁挂炉注入 28 字节二进制控制帧（标准 CRC-8 校验）。
     - **官方微信小程序 100% 正常同步**：上下行报文原样双向透传至腾讯云，手机小程序随时可看可操作。
     - **燃烧状态实时监测**：解析上行帧状态字（`b6` / `b12` / `b13`），在 Web 界面区分显示 **「🔥 燃烧中」**、**「未点火(仅循环)」** 与 **「未燃烧」**。
     - **断网与重启容灾**：上游域名支持多节点 IP 自动回退；外网中断时自动切换本地离线兜底应答；全局强制 15 秒 HTTP 超时 + 轮询锁与状态锁分离，路由器重启后 15 秒内自动恢复、Web 控制台永不卡死。
3. **联动策略（Web 页面实时可调，持久化写入 `config.json`）**
   - **三档动态采暖水温（强限制 `40~50℃`）**：按当前开阀房间数（1 屋 / 2 屋 / 3 屋及以上）自动设定采暖水温，推荐配置 `42 / 45 / 48℃`，支持一键手动锁定水温或手动直控。
   - **全关停泵与热电阀防抖**：
     - 全关停泵防抖推荐 **`120~180 秒`**：6 屋全部关阀持续达标 → 切换壁挂炉为夏季模式停泵（保留生活热水）。
     - 开阀启动防抖推荐 **`120~300 秒`**：匹配地暖分集水器电热执行器物理开阀时间，避免冲开旁通阀。
     - 内置 10 分钟冬夏模式切换冷却、3 分钟调温冷却与温控器离线保护。
   - **断网防失温自动回退**：
     - 若米家云端因宽带断网连续不可达超过 **30 分钟**，且断网前 **24 小时内有开阀记录**（自动持久化于 `.secrets/runtime_state.json`，确认处于取暖季；非取暖季不误触发），若壁挂炉恰好停留在夏季模式，中继会自动通过本地连接切回 **冬季模式 45℃** 保障基础供暖。
   - **家人只读浏览 + 操作密码保护**：
     - Web 控制台无需密码即可随时查看全部实时状态与手动刷新；保存策略配置、手动调温/切冬夏等所有写入与控制接口均需通过 6 位数字管理密码校验（通过环境变量 `CONTROL_PIN` 配置，默认 `123456`），防止家人误触。

---

## 目录结构

```text
MiHomeAgent/
├── app/
│   ├── boiler_protocol.py     # 28 字节串口帧编解码 + CRC-8 + 燃烧状态解析
│   ├── mqtt_relay_boiler.py   # 内置透明 MQTT 中继（监听 18830，透传腾讯云）
│   ├── boiler_client.py       # 迪森云端 HTTP API 客户端（备用模式）
│   ├── mijia_client.py        # 米家温控器批量读取客户端
│   ├── config.py              # 持久化配置管理（Docker 单文件挂载安全写入）
│   ├── controller.py          # 联动控制状态机（锁分离防阻塞）
│   └── web.py                 # 中文响应式 Web 控制台（端口 8099）
├── docs/
│   ├── boiler_mqtt_protocol.md         # 壁挂炉底层 MQTT 与二进制帧协议文档
│   ├── devotion_api.md                 # 迪森小程序云端 API 文档（备用）
│   └── mijia_thermostats_inventory.json # 6 屋米家温控器设备清单
├── scripts/
│   ├── probe_mijia.py         # 首次米家扫码登录与设备探测脚本
│   └── mqtt_sniffer.py        # 独立 MQTT 透明中继抓包工具
├── tests/
│   └── test_boiler_protocol.py # 协议编解码与 14 组实机抓包帧单元测试
├── .secrets/
│   └── mijia_auth.json        # 米家登录凭证（已加入 .gitignore，不入库）
├── config.json                # 运行时配置（Web 修改后自动保存）
├── main.py                    # 服务入口
├── requirements.txt
├── Dockerfile
└── docker-compose.yml
```

---

## 群晖 NAS（`192.168.50.10`）零 SSH 部署步骤

### 1. 上传文件到 `/volume1/docker/MiHomeAgent`
通过 DSM **File Station** 将项目上传至 `/docker/MiHomeAgent`，务必检查以下两项：
- 根目录包含 `Dockerfile`、`docker-compose.yml`、`config.json`、`main.py`、`requirements.txt`、`app/`；
- **`.secrets/mijia_auth.json` 已存在**（Synology Drive 默认可能忽略 `.` 开头隐藏目录，如缺失请手动通过 File Station 上传）。

### 2. 检查群晖 DSM 防火墙
打开 **控制面板 → 安全性 → 防火墙 → 编辑规则**：
- 确保来源 IP `192.168.50.0/255.255.255.0` 已允许访问 TCP 端口 **`8099, 18830`**（或已放行 `192.168.50.0/24` 全部端口）。

### 3. 在 Container Manager 中一键构建启动（DSM 7.2+）
1. 打开 **Container Manager → 项目 (Project) → 新增**；
2. 项目名称填 `mihome-agent`，路径选择 `/docker/MiHomeAgent`；
3. 弹窗提示检测到现有 `docker-compose.yml` 时，选择 **「使用现有的 docker-compose.yml」**；
4. 在「网页门户设置」一步**保持不勾选**（不要启用 Web Station），直接点下一步 → 完成；
5. 等待自动构建完成并显示 `Container mihome-agent Started (Exit Code: 0)`。

> **老版 DSM（7.1 及以下，无「项目」菜单）免 SSH 方案**：在 **控制面板 → 任务计划** 新建一个未启用的 `root` 用户自定义脚本任务，命令填 `cd /volume1/docker/MiHomeAgent && docker-compose up -d --build`，手动点一次「运行」即可。

### 4. 日常更新代码（零 SSH，秒生效）
因为 `docker-compose.yml` 已直接挂载 `./app:/app/app` 和 `./main.py:/app/main.py`：
1. 在 DSM **File Station** 将修改后的 `.py` 文件覆盖上传到 `/docker/MiHomeAgent/` 对应路径；
2. 打开 **Container Manager → 容器**，选中 `mihome-agent` 点 **「操作 → 重启」**，3 秒立刻生效，无需重新构建镜像！

---

## Padavan 路由器（`192.168.50.1`）持久化配置

### 1. 绑定静态 DHCP
在 Padavan **「内部网络 (LAN) → DHCP 服务器 → 手动指定 IP」** 固定以下两台设备 IP：
- 小松鼠壁挂炉（`CRM800_XXXX`）→ `192.168.50.134`
- 群晖 NAS → `192.168.50.10`

### 2. 配置防火墙持久化转发脚本
进入 Padavan **「自定义设置 → 脚本 → 在防火墙规则启动后执行」**，在末尾粘贴以下两行并点击 **应用设置**（**切勿添加 `-d <公网IP>`**，因为腾讯云 IoT Hub 会动态轮换 IP）：
```sh
iptables -t nat -I PREROUTING 1 -s 192.168.50.134 -p tcp --dport 1883 -j DNAT --to-destination 192.168.50.10:18830
iptables -t nat -I POSTROUTING 1 -s 192.168.50.134 -d 192.168.50.10 -p tcp --dport 18830 -j MASQUERADE
```

### 3. 生效与验收
1. 重启一次 Padavan 路由器（自动清空历史测试规则并应用上述持久化脚本）；
2. 浏览器访问 **`http://192.168.50.10:8099`**；
3. 确认顶部显示双绿徽章：**`自动联动运行中`** + **`本地 MQTT 中继在线（免 Token · 小程序同步）`**，且 6 屋温控器、壁挂炉出水/目标温度与燃烧状态均实时更新。

---

## 本地开发与验证

```powershell
# 运行全部协议与 CRC-8 单元测试
python -m unittest discover -s tests -v

# Windows 本地直接启动服务
python main.py
```
