"""米家地暖温控器探测脚本：扫码登录并读取所有房间的温控器模型、属性定义与实时状态。"""

import argparse
import json
import os
import sys
from pathlib import Path

import qrcode
from mijiaAPI import get_device_info, mijiaAPI

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
SECRETS_DIR = ROOT / ".secrets"
AUTH_PATH = SECRETS_DIR / "mijia_auth.json"
SPEC_CACHE_DIR = SECRETS_DIR / "miot_spec_cache"
QR_IMG_PATH = SECRETS_DIR / "mijia_qr.png"
OUTPUT_PATH = ROOT / "docs" / "mijia_thermostats_inventory.json"

THERMOSTAT_KEYWORDS = (
    "thermostat",
    "heater",
    "floor",
    "valve",
    "climate",
    "温控",
    "地暖",
    "采暖",
    "暖气",
    "分集水",
)


def login_with_qr(api: mijiaAPI, open_qr: bool) -> None:
    if api.available:
        print("[OK] 已检测到有效的米家登录凭证，跳过扫码。")
        return

    login_data = api._get_qr_login_data()
    if login_data.get("refreshed"):
        print("[OK] 已自动刷新米家登录凭证，跳过扫码。")
        return

    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    qr = qrcode.QRCode(border=2, box_size=10)
    qr.add_data(login_data["loginUrl"])
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    img.save(QR_IMG_PATH)

    print("\n=== 请使用手机【米家 App】扫描二维码登录（有效期 120 秒）===")
    print(f"本地二维码图片: {QR_IMG_PATH}")
    print(f"在线二维码链接: {login_data.get('qr', '')}\n")
    try:
        qr.print_ascii(invert=True)
    except Exception:
        pass

    if open_qr and os.name == "nt":
        try:
            os.startfile(str(QR_IMG_PATH))
            print("[INFO] 已在系统中自动弹出二维码图片窗口，请用米家 App 扫码确认。")
        except Exception as exc:
            print(f"[WARN] 自动打开二维码图片失败: {exc}，请手动打开 {QR_IMG_PATH}")

    print("等待扫码确认中...")
    api._complete_qr_login(login_data)
    print("[OK] 米家登录成功！凭证已保存到 .secrets/mijia_auth.json\n")


def build_room_map(api: mijiaAPI) -> dict[str, dict[str, str]]:
    did_to_loc: dict[str, dict[str, str]] = {}
    homes = api.get_homes_list()
    for home in homes:
        home_name = home.get("name", "")
        for did in home.get("dids", []) or []:
            did_to_loc[str(did)] = {"home": home_name, "room": "未分配房间"}
        for room in home.get("roomlist", []) or []:
            room_name = room.get("name", "")
            for did in room.get("dids", []) or []:
                did_to_loc[str(did)] = {"home": home_name, "room": room_name}
    return did_to_loc


def is_thermostat(dev: dict) -> bool:
    blob = " ".join(
        str(dev.get(k, "") or "") for k in ("name", "model", "spec_type")
    ).lower()
    return any(kw in blob for kw in THERMOSTAT_KEYWORDS)


def chunked(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def main() -> None:
    parser = argparse.ArgumentParser(description="探测米家地暖温控器及实时属性")
    parser.add_argument("--open-qr", action="store_true", help="Windows 下自动弹出二维码图片")
    parser.add_argument("--all-specs", action="store_true", help="对所有有 spec_type 的设备拉取属性")
    args = parser.parse_args()

    api = mijiaAPI(auth_data_path=str(AUTH_PATH))
    login_with_qr(api, open_qr=args.open_qr)

    room_map = build_room_map(api)
    devices = api.get_devices_list()
    try:
        shared = api.get_shared_devices_list()
        seen = {d["did"] for d in devices}
        for d in shared:
            if d["did"] not in seen:
                devices.append(d)
    except Exception:
        pass

    print(f"共发现 {len(devices)} 个米家设备：\n")
    all_summary = []
    thermostats = []
    for idx, d in enumerate(devices, 1):
        did = str(d.get("did", ""))
        loc = room_map.get(did, {"home": "", "room": ""})
        entry = {
            "did": did,
            "name": d.get("name", ""),
            "home": loc["home"],
            "room": loc["room"],
            "model": d.get("model", ""),
            "spec_type": d.get("spec_type", ""),
            "isOnline": d.get("isOnline", None),
            "parent_id": d.get("parent_id", ""),
        }
        all_summary.append(entry)
        tag = "[温控候选]" if is_thermostat(d) else "          "
        print(
            f"{idx:2d}. {tag} [{loc['room'] or '未知房间'}] {entry['name']} | "
            f"model={entry['model']} | online={entry['isOnline']} | did={did}"
        )
        if args.all_specs or is_thermostat(d):
            thermostats.append(entry)

    if not thermostats:
        print("\n[WARN] 未按关键词自动匹配到温控器，请根据上方列表确认温控器 model/name。")
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT_PATH.write_text(
            json.dumps({"all_devices": all_summary, "thermostats": []}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"已将全量设备摘要保存到: {OUTPUT_PATH}")
        return

    print(f"\n=== 开始解析 {len(thermostats)} 个温控器候选设备的 MIoT Spec 与实时状态 ===")
    SPEC_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    spec_by_type: dict[str, dict] = {}
    prop_requests = []
    prop_meta: dict[tuple[str, int, int], dict] = {}

    for dev in thermostats:
        st = dev["spec_type"]
        if not st:
            continue
        if st not in spec_by_type:
            try:
                spec_by_type[st] = get_device_info(st, cache_path=SPEC_CACHE_DIR)
            except Exception as exc:
                print(f"[WARN] 获取 Spec 失败 ({st}): {exc}")
                spec_by_type[st] = {}
        spec = spec_by_type[st]
        for prop in spec.get("properties", []):
            if "r" not in prop.get("rw", ""):
                continue
            siid = prop["method"]["siid"]
            piid = prop["method"]["piid"]
            prop_requests.append({"did": dev["did"], "siid": siid, "piid": piid})
            prop_meta[(dev["did"], siid, piid)] = prop

    readings_by_did: dict[str, list[dict]] = {d["did"]: [] for d in thermostats}
    for batch in chunked(prop_requests, 20):
        try:
            resp = api.get_devices_prop(batch)
            if isinstance(resp, dict):
                resp = [resp]
        except Exception as exc:
            print(f"[WARN] 批量读取属性失败: {exc}")
            continue
        for item in resp:
            did = str(item.get("did", ""))
            siid = item.get("siid")
            piid = item.get("piid")
            meta = prop_meta.get((did, siid, piid), {})
            val = item.get("value")
            val_label = None
            if meta.get("value-list") and val is not None:
                for vl in meta["value-list"]:
                    if vl.get("value") == val:
                        val_label = vl.get("desc_zh_cn") or vl.get("description")
                        break
            readings_by_did.setdefault(did, []).append(
                {
                    "siid": siid,
                    "piid": piid,
                    "name": meta.get("name", ""),
                    "description": meta.get("description", ""),
                    "rw": meta.get("rw", ""),
                    "value": val,
                    "value_label": val_label,
                    "code": item.get("code"),
                    "updateTime": item.get("updateTime"),
                }
            )

    detailed = []
    for dev in thermostats:
        did = dev["did"]
        spec = spec_by_type.get(dev["spec_type"], {})
        props = readings_by_did.get(did, [])
        print(f"\n--- [{dev['room']}] {dev['name']} ({dev['model']}, did={did}, online={dev['isOnline']}) ---")
        for p in props:
            label = f" ({p['value_label']})" if p["value_label"] else ""
            status = "" if p["code"] == 0 else f" [ERR code={p['code']}]"
            print(
                f"  siid={p['siid']:2d} piid={p['piid']:2d} [{p['rw']:2s}] "
                f"{p['name']:24s} = {p['value']}{label}{status}  # {p['description']}"
            )
        detailed.append(
            {
                **dev,
                "spec_name": spec.get("name", ""),
                "properties_spec": spec.get("properties", []),
                "live_readings": props,
            }
        )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(
        json.dumps(
            {"all_devices": all_summary, "thermostats": detailed},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n[DONE] 完整设备清单与实时状态已保存到: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
