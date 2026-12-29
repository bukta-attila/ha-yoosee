import sys
import types
import unittest
from unittest import mock

import _support
from test_controller import _Entry, _Hass, ctl
from yoosee_cloud import local
from yoosee_cloud.const import CONF_LIVE, CONF_SOURCE, DOMAIN

DEV = 10000001


def _api_module():
    def keep(f):
        return f

    ws = types.SimpleNamespace(websocket_command=lambda schema: keep, async_response=keep)
    names = {
        "homeassistant.components": {"websocket_api": ws},
        "homeassistant.components.http": {"HomeAssistantView": object},
        "homeassistant.components.http.auth": {"async_sign_path": None},
        "homeassistant.helpers": {"entity_registry": None},
        "voluptuous": {k: mock.Mock(side_effect=lambda x=None, *a, **kw: x)
                       for k in ("Optional", "Required", "Coerce", "All", "Range", "Length")},
        "aiohttp": {"web": types.SimpleNamespace(Request=object, StreamResponse=object)},
    }
    mods = {}
    for name, attrs in names.items():
        mods[name] = types.ModuleType(name)
        vars(mods[name]).update(attrs)
    with mock.patch.dict(sys.modules, mods), mock.patch.object(sys.modules["homeassistant.core"], "callback", keep, create=True):
        from yoosee_cloud import api
    return api


api = _api_module()


class LiveCheckTest(unittest.IsolatedAsyncioTestCase):
    async def check(self, found, **settings):
        account = ctl.Account(_Hass(), _Entry({}, {DEV: settings}))
        hass = types.SimpleNamespace(data={DOMAIN: {"e1": account}})
        connection = mock.Mock()
        with mock.patch.object(local, "discover", mock.AsyncMock(return_value=found)):
            await api.ws_live_check(hass, connection, {"id": 1, "entry_id": "e1", "device_id": DEV})
        return connection.send_result.call_args.args[1]["error"]

    async def test_reports_only_a_missing_local_camera(self):
        self.assertEqual(await self.check({}, **{CONF_SOURCE: "local"}), "not_local")
        self.assertIsNone(await self.check({DEV: "192.168.1.50"}, **{CONF_SOURCE: "local"}))
        self.assertIsNone(await self.check({}, **{CONF_SOURCE: "auto"}))
        self.assertIsNone(await self.check({}, **{CONF_SOURCE: "local", CONF_LIVE: "camera.other"}))


if __name__ == "__main__":
    unittest.main()
