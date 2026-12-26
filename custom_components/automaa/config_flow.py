"""Select offline data or pair one HTTPS source as a read-only device."""

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_CODE
from homeassistant.helpers import selector

from . import transport
from .automaa_status import InvalidStatus, read_snapshot
from .automaa_status.remote import RemoteError
from .coordinator import DEMO, DOMAIN, ECOSYSTEM, FILE, REMOTE, observe, source

CLIENTS = {
    "maa-cli": "MAA CLI",
    "maa-core": "MaaCore",
    "maa-wpf": "MAA Windows",
    "mxu": "MaaEnd · MXU (experimental)",
}


class AutoMAAFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=[DEMO, FILE, REMOTE, ECOSYSTEM])

    async def async_step_ecosystem(self, user_input=None) -> ConfigFlowResult:
        errors = {}
        kind, port = "maa-cli", 0
        if user_input is not None:
            kind, port = user_input["kind"], user_input["port"]
            if type(port) is not int or not 0 <= port <= 65535 or (port and kind != "mxu"):
                errors["base"] = "invalid_port"
            else:
                await self.async_set_unique_id(kind)
                self._abort_if_unique_id_configured()
                try:
                    await self.hass.async_add_executor_job(observe, self.hass, kind, port)
                except InvalidStatus:
                    errors["base"] = "invalid_observation"
                else:
                    return self.async_create_entry(
                        title=CLIENTS[kind], data={"mode": kind, "port": port}
                    )
        return self.async_show_form(
            step_id=ECOSYSTEM,
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("kind", default=kind): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                {"label": title, "value": key} for key, title in CLIENTS.items()
                            ]
                        )
                    ),
                    vol.Required("port", default=port): int,
                }
            ),
        )

    async def async_step_demo(self, user_input=None) -> ConfigFlowResult:
        return await self._select(DEMO, "AutoMAA Demo")

    async def async_step_file(self, user_input=None) -> ConfigFlowResult:
        return await self._select(FILE, "AutoMAA JSON")

    async def _select(self, mode: str, title: str) -> ConfigFlowResult:
        await self.async_set_unique_id(mode)
        self._abort_if_unique_id_configured()
        try:
            await self.hass.async_add_executor_job(read_snapshot, source(self.hass, mode))
        except InvalidStatus:
            return self.async_abort(reason="invalid_snapshot")
        return self.async_create_entry(title=title, data={"mode": mode})

    async def async_step_remote(self, user_input=None) -> ConfigFlowResult:
        await self.async_set_unique_id(REMOTE)
        self._abort_if_unique_id_configured()
        return await self._pair(user_input)

    async def async_step_reauth(self, entry_data) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None) -> ConfigFlowResult:
        return await self._pair(user_input, self._get_reauth_entry())

    async def _pair(self, user_input, entry=None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            origin = entry.data["origin"] if entry else user_input["origin"]
            try:
                client = transport.client(self.hass, origin)
                token = await client.pair(user_input[CONF_CODE])
            except RemoteError as err:
                errors["base"] = str(err)
            else:
                if entry:
                    return self.async_update_reload_and_abort(
                        entry, data_updates={CONF_ACCESS_TOKEN: token}
                    )
                return self.async_create_entry(
                    title="AutoMAA HTTPS",
                    data={"mode": REMOTE, "origin": client.origin, CONF_ACCESS_TOKEN: token},
                )
        fields = {}
        if not entry:
            fields[vol.Required("origin")] = str
        fields[vol.Required(CONF_CODE)] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        )
        return self.async_show_form(
            step_id="reauth_confirm" if entry else REMOTE,
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={"origin": entry.data["origin"]} if entry else None,
        )
