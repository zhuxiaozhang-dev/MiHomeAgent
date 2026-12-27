"""MiHomeAgent 服务入口：支持本地透明 MQTT 中继模式（永久免 Token）与云端 API 备用模式。"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
from pathlib import Path

import requests

from app.boiler_client import DevotionBoilerClient
from app.config import ConfigStore
from app.controller import HeatingController
from app.mijia_client import MijiaThermostatClient
from app.mqtt_relay_boiler import MqttRelayBoilerClient
from app.web import start_web_server

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent


def setup_logging() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def patch_requests_default_timeout(default_timeout: float = 15.0) -> None:
    """为所有 requests 调用注入默认超时，防止路由器重启时第三方库（如 mijiaAPI）永久阻塞。"""
    orig_request = requests.Session.request

    def _request_with_timeout(self, method, url, *args, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = default_timeout
        return orig_request(self, method, url, *args, **kwargs)

    requests.Session.request = _request_with_timeout  # type: ignore[method-assign]


def main() -> None:
    setup_logging()
    patch_requests_default_timeout(15.0)
    parser = argparse.ArgumentParser(description="MiHomeAgent 地暖壁挂炉智能联动服务")
    parser.add_argument("--config", default=str(ROOT / "config.json"), help="配置文件路径")
    parser.add_argument("--secrets-dir", default=str(ROOT / ".secrets"), help="凭证目录路径")
    parser.add_argument("--mode", choices=["mqtt_relay", "cloud_api"], default=None, help="临时覆盖壁挂炉通信模式")
    parser.add_argument("--once", action="store_true", help="仅执行一次采集与策略评估并打印结果后退出")
    args = parser.parse_args()

    config_store = ConfigStore(Path(args.config))
    cfg = config_store.get()
    secrets_dir = Path(args.secrets_dir)
    mode = args.mode or cfg.boiler_mode

    mijia_client = MijiaThermostatClient(
        auth_path=secrets_dir / "mijia_auth.json",
        thermostat_models=cfg.thermostat_models,
    )

    relay_client: MqttRelayBoilerClient | None = None
    if mode == "mqtt_relay":
        relay_client = MqttRelayBoilerClient(
            listen_host=cfg.mqtt_listen_host,
            listen_port=cfg.mqtt_listen_port,
            upstream_host=cfg.mqtt_upstream_host,
            upstream_port=cfg.mqtt_upstream_port,
            product_id=cfg.mqtt_product_id,
            device_sn=cfg.mqtt_device_sn,
            device_id=cfg.boiler_device_id,
        )
        boiler_client = relay_client
    else:
        boiler_client = DevotionBoilerClient(
            token_path=secrets_dir / "boiler_token.txt",
            device_id=cfg.boiler_device_id,
            base_url=cfg.boiler_base_url,
        )

    controller = HeatingController(
        config_store,
        mijia_client,
        boiler_client,
        state_path=secrets_dir / "runtime_state.json",
    )

    if args.once:
        snap = controller.run_once()
        print(json.dumps(snap, ensure_ascii=False, indent=2))
        return

    if relay_client is not None:
        relay_client.start()

    controller.start()
    server = start_web_server(config_store, controller)

    def _shutdown(*_args):
        logging.getLogger("mihome_agent").info("收到退出信号，正在停止服务...")
        controller.stop()
        if relay_client is not None:
            relay_client.stop()
        server.shutdown()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    try:
        server.serve_forever()
    finally:
        controller.stop()
        if relay_client is not None:
            relay_client.stop()
        server.server_close()


if __name__ == "__main__":
    main()
