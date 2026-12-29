from __future__ import annotations

import asyncio
import logging
import re
from collections import deque

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .cloud_devices import devices
from .const import (CONF_ACCOUNT, CONF_ACCOUNT_PASSWORD, CONF_DEVICE_ID, CONF_LOGIN_REGION, CONF_P2P,
                    CONF_RTSP_PASSWORD, DOMAIN)
from .controller import Account, camera_subentries
from .gwell.client import GwellError
from .login import LoginUnavailable

_PACKAGE = logging.getLogger(__package__)
RECORD_LEVEL = logging.DEBUG - 1
MAX_LINES = 10_000
MAX_PROBLEMS = 50
PROBLEM = re.compile(r"WARNING|ERROR|fail|no answer|refused|timed out", re.I)
NOISE = re.compile(r"marker |got .* ack, \d+ bytes, flags|got \S+ (heartbeat|mesg)|send \S+ (heartbeat|mesg), try 1,")
SHOWN_FIELD = re.compile(r"model|version|type|category|online|status|product|ability|support|p2p|devicecate|devfuncode|^properties$|devconfig", re.I)
SECRET_FIELD = re.compile(r"key|token|secret|pass|pwd|user|name|sn$|mac|ip$|url", re.I)
RTSP_URL = re.compile(r"rtsp://\S+")
TOKEN_PARAM = re.compile(r"\b(auth|authSig|token)=[^&\s\"']+")
ADDRESS = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


class _Recorder(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(module)s: %(message)s"))
        self.lines: deque[str] = deque(maxlen=MAX_LINES)

    def emit(self, record: logging.LogRecord) -> None:
        if not NOISE.match(record.getMessage()):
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


def _secrets(hass: HomeAssistant) -> dict[str, str]:
    found = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        p2p = entry.data.get(CONF_P2P) or {}
        values = [entry.data.get(CONF_ACCOUNT), entry.data.get(CONF_ACCOUNT_PASSWORD),
                  *(v for k, v in p2p.items() if k not in ("area", "reg_region"))]
        account = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        values += [c._device_password for c in account.cameras.values()] if account else []
        for n, sub in enumerate(camera_subentries(entry).values(), 1):
            values.append(sub.data.get(CONF_RTSP_PASSWORD))
            found.update({v: f"<camera {n}>" for v in (str(sub.data[CONF_DEVICE_ID]), sub.title) if v})
        found.update({str(v): "<hidden>" for v in values if len(str(v or "")) > 3})
    return found


def _mask(text: str, secrets: dict[str, str]) -> str:
    for value in sorted(secrets, key=len, reverse=True):
        text = re.sub(rf"(?<![^\W_]){re.escape(value)}(?![^\W_])", secrets[value], text)
        if re.fullmatch(r"-?\d+", value):
            text = text.replace((int(value) & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little").hex(), secrets[value])
    return ADDRESS.sub("<ip>", TOKEN_PARAM.sub(r"\1=<hidden>", RTSP_URL.sub("rtsp://<hidden>", text)))


def _model(item: dict) -> dict:
    found = {k: _model(v) if isinstance(v, dict) else v for k, v in item.items()
             if isinstance(v, dict) or SHOWN_FIELD.search(k) and not SECRET_FIELD.search(k)}
    return {k: v for k, v in found.items() if v != {}}


async def _models(account: Account) -> dict[str, object]:
    try:
        return {str(i["devId"]): _model(i) for i in devices(await account.device_list())}
    except (GwellError, LoginUnavailable, OSError) as e:
        _PACKAGE.debug("camera list failed: %s", e)
        return {}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    account = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    models = await _models(account) if account else {}
    cameras = [{
        "camera": n, "type": "IoTVideo" if c.is_iot else "Gwell", "id_digits": len(str(c.dev_id)), "source": c.source,
        "rtsp_password_set": bool(c.subentry.data.get(CONF_RTSP_PASSWORD)), "state": c.state,
        "live_view": "local" if c.rtsp_live else "cloud" if c.live else "off",
        "rtsp_transport": c.rtsp_transport, "local_rtsp_failed": c._rtsp_failed_at is not None, "last_live_error": c._live_error,
        "device": models.get(str(c.dev_id), "not in the camera list"),
    } for n, c in enumerate(account.cameras.values(), 1)] if account else []
    text = "\n".join(_recorder.lines)
    log = (await asyncio.to_thread(_mask, text, _secrets(hass))).splitlines()
    return {"region": entry.data.get(CONF_LOGIN_REGION), "cameras": cameras,
            "problems": [line for line in log if PROBLEM.search(line)][-MAX_PROBLEMS:], "log": log}
