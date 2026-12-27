# 小松鼠壁挂炉（迪森智慧家庭）云端 API 逆向记录

> 本文档已脱敏，不包含个人手机号、OpenID 及有效 Token。

## 基本信息

- **Base URL**: `https://dszk.devotiongroup.com`
- **鉴权方式**: HTTP Header `Authorization: Bearer <JWT>`
- **JWT 有效期**: `43200` 秒（12 小时），由微信 `wx.login()` 临时 `code` 调用 `UserIsAny` 换取。
- **待解决**: 长期无人值守运行需要确认不依赖微信小程序 `code` 的自动续期/密码登录方式，或壁挂炉本地局域网协议。

---

## 核心接口列表

### 1. 微信登录换取 Token
```http
GET /web/api/SysUser/UserIsAny?code=<wx_login_code>
```
- 响应 `data.token` 为 Bearer JWT，`data.id` 为 `userId`。

### 2. 查询家庭与设备列表
```http
GET /web/api/Family/getFamilyIndex?userId=<userId>
GET /web/api/device/getDeviceListByFId?familyId=<familyId>&productId=0
```
- 获取壁挂炉 `deviceId`（例如 `10000`）、`deviceSn`、`deviceModel`。

### 3. 触发设备实时状态上报
```http
GET /web/api/commandbgl/bglSelect?deviceId=<deviceId>
```
- 小程序每 5 秒轮询一次，先调用 `bglSelect` 通知设备上报，再调用 `bgl_get` 读取最新数据。

### 4. 读取壁挂炉实时状态
```http
GET /web/api/commandbgl/bgl_get?deviceId=<deviceId>
```
返回 `data` 关键字段说明：

| 字段 | 类型 | 含义（实测验证） |
|---|---|---|
| `online` | bool | 在线状态 |
| `switchs` | bool | 电源开关 |
| `season` | bool | **注意：`false` = 冬季（采暖开启），`true` = 夏季（仅卫浴热水，采暖关闭）** |
| `room_temperature` | float | **当前采暖出水温度（℃）**（实测点火加热时 32→41℃ 实时爬升） |
| `preset_temperature` | float | 采暖目标水温（℃） |
| `heatTempMin` / `heatTempMax` | int | 采暖水温可调范围（`35 ~ 60`℃） |
| `iscainuan` | bool | 当前是否处于采暖运行中 |
| `isweiyu` | bool | 当前是否处于卫浴用水中 |
| `weiyuwendu` / `weiyutarget` | float | 生活热水当前水温 / 目标水温（℃） |
| `isfault` / `errorCode` / `error` | bool/str | 故障标志与故障码（注意 `isfault=false` 时 `errorCode` 可能是历史残留） |
| `rssi` | str | Wi-Fi 信号强度 |

### 5. 调节采暖目标水温
```http
GET /web/api/commandbgl/bgl_tj?deviceId=<deviceId>&value=<35..60>
```
- `value`: 整数温度值，范围 `35` ~ `60`（需落在 `heatTempMin` ~ `heatTempMax` 内）。

### 6. 切换冬季 / 夏季模式（开启 / 关闭采暖）
```http
GET /web/api/commandbgl/BGL_Season?deviceId=<deviceId>&season=<true|false>
```
- **⚠️ 参数与查询返回值相反**：
  - `season=false` → 切换为 **夏季模式**（关闭采暖，仅生活热水；之后 `bgl_get` 返回 `season: true`）
  - `season=true` → 切换为 **冬季模式**（开启采暖；之后 `bgl_get` 返回 `season: false`）
