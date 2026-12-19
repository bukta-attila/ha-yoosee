from __future__ import annotations

import asyncio
import json
import logging
import platform
import re
from collections import deque

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .cloud_devices import devices
from .const import CONF_ACCOUNT, CONF_ACCOUNT_PASSWORD, CONF_LOGIN_REGION, CONF_P2P, CONF_RTSP_PASSWORD, DOMAIN
from .controller import Controller
from .gwell.client import GwellError
from .login import LoginUnavailable

_PACKAGE = logging.getLogger(__package__)
RECORD_LEVEL = logging.DEBUG - 1
MAX_LINES = 10_000
SHOWN_FIELD = re.compile(r"model|version|type|category|online|status|product|ability|support|p2p", re.I)
SECRET_FIELD = re.compile(r"key|token|secret|pass|pwd|user|name|sn$|mac|ip$|url", re.I)
TOKEN_PARAM = re.compile(r"\b(auth|authSig|token)=[^&\s\"']+")
ADDRESS = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


class _Recorder(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(module)s: %(message)s"))
        self.lines: deque[str] = deque(maxlen=MAX_LINES)

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))
        parent = _PACKAGE.parent
        if _PACKAGE.level != RECORD_LEVEL or record.levelno >= parent.getEffectiveLevel():
            parent.callHandlers(record)


class _Related(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if not record.name.startswith(_PACKAGE.name) and "yoosee" in (line := _recorder.format(record)).lower():
            _recorder.lines.append(line)


_recorder = _Recorder()
_related = _Related(logging.WARNING)


def start_recording() -> None:
    if _recorder not in _PACKAGE.handlers:
        _PACKAGE.addHandler(_recorder)
        _PACKAGE.propagate = False
        logging.getLogger().addHandler(_related)
    if _PACKAGE.level == logging.NOTSET:
        _PACKAGE.setLevel(RECORD_LEVEL)


def _secrets(accounts) -> dict[str, str]:
    found = {}
    for account in accounts:
        data = account.entry.data
        p2p = data.get(CONF_P2P) or {}
        values = [data.get(CONF_ACCOUNT), data.get(CONF_ACCOUNT_PASSWORD),
                  *(v for k, v in p2p.items() if k not in ("area", "reg_region"))]
        for dev, c in account.cameras.items():
            values += [c.subentry.data.get(CONF_RTSP_PASSWORD), c._device_password]
            found[str(dev)] = "<camera id>"
            if c.subentry.title:
                found[c.subentry.title] = "<camera name>"
        found.update({str(v): "<hidden>" for v in values if len(str(v or "")) > 3})
    return found


def _mask(text: str, secrets: dict[str, str]) -> str:
    for value in sorted(secrets, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", secrets[value], text)
    return ADDRESS.sub("<ip>", TOKEN_PARAM.sub(r"\1=<hidden>", text))


def _shape(value, name: str = ""):
    if isinstance(value, dict):
        return {k: _shape(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_shape(v, name) for v in value]
    if SHOWN_FIELD.search(name) and not SECRET_FIELD.search(name):
        return value
    return f"<{type(value).__name__} {len(str(value))}>"


async def _model(c: Controller) -> str:
    try:
        items = devices(await c.hub.device_list())
    except (GwellError, LoginUnavailable, OSError) as e:
        return f"camera list failed: {e}"
    return json.dumps(_shape(next((i for i in items if str(i["devId"]) == str(c.dev_id)), None)))


async def debug_log(hass: HomeAssistant, c: Controller) -> str:
    version = (await async_get_integration(hass, DOMAIN)).version
    head = [
        f"Yoosee {version}, Home Assistant {HA_VERSION}, Python {platform.python_version()}, "
        f"{platform.system()} {platform.machine()}, {dt_util.now().isoformat()}",
        f"camera: {'IoTVideo' if c.is_iot else 'Gwell'}, {len(str(c.dev_id))} digit id, source {c.source}, "
        f"RTSP password set {bool(c.subentry.data.get(CONF_RTSP_PASSWORD))}, "
        f"account region {c.entry.data.get(CONF_LOGIN_REGION)}, state {c.state}, live {c.live}",
        f"device: {await _model(c)}", "",
    ]
    text = "\n".join([*head, *_recorder.lines]) + "\n"
    return await asyncio.to_thread(_mask, text, _secrets(hass.data[DOMAIN].values()))
