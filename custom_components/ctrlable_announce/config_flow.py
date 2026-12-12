"""Config flow for Ctrlable Announcements."""
from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from . import takeover
from .api import AddonApiClient, CannotConnectError, InvalidAuthError
from .const import CONF_ADDON_URL, CONF_BEARER_TOKEN, CONF_OLD_SENSOR_ID, CONF_SATELLITES, DOMAIN

_LOGGER = logging.getLogger(__name__)


def _default_addon_url(hass) -> str:
    try:
        from urllib.parse import urlparse
        raw = hass.config.internal_url or hass.config.external_url or ""
        host = urlparse(str(raw)).hostname or "homeassistant.local"
    except Exception:
        host = "homeassistant.local"
    return f"http://{host}:8099"


def _title(url: str, satellites: str = "") -> str:
    # Two entries look identical in the UI otherwise, and picking the wrong one
    # to edit is how a migration gets undone.
    return f"Ctrlable Announcements ({satellites or url})"


class CtrlableAnnounceConfigFlow(ConfigFlow, domain=DOMAIN):  # type: ignore[call-arg]
    VERSION = 1

    _found: dict | None = None

    # ── Taking over from Ctrlable Snapcast TTS (the old name) ───────────────
    async def _take_over(self, old, url: str | None = None, token: str | None = None) -> FlowResult:
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415
        entities = takeover.snapshot(er.async_get(self.hass), old.entry_id)
        data = takeover.entry_data(old, entities, url, token)
        # Removing the old entry frees its entity ids; the new entry's setup puts
        # every entity back on them before anything else can (takeover.restore).
        await self.hass.config_entries.async_remove(old.entry_id)
        return self.async_create_entry(
            title=_title(data[CONF_ADDON_URL], data.get(CONF_SATELLITES, "")), data=data)

    async def async_step_import(self, data: dict) -> FlowResult:
        """Started by Studio or by the user step: take over one old entry."""
        old = self.hass.config_entries.async_get_entry(data.get("takeover", ""))
        if old is None or old not in takeover.waiting(self.hass):
            return self.async_abort(reason="nothing_to_take_over")
        return await self._take_over(old)

    async def async_step_takeover(self, user_input: dict | None = None) -> FlowResult:
        olds = takeover.waiting(self.hass)
        if not olds:
            return await self.async_step_user()
        if user_input is None:
            return self.async_show_form(
                step_id="takeover",
                description_placeholders={
                    "found": ", ".join(o.data.get(CONF_ADDON_URL, "?") for o in olds)})
        for extra in olds[1:]:
            self.hass.async_create_task(self.hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data={"takeover": extra.entry_id}))
        return await self._take_over(olds[0])

    # ── Found by the Hardware Manager (its proxy add-on tells the Supervisor) ─
    async def async_step_hassio(self, discovery_info) -> FlowResult:
        cfg = dict(getattr(discovery_info, "config", None) or {})
        url = str(cfg.get("url") or "").rstrip("/")
        token = str(cfg.get("token") or "")
        if not url or not token:
            return self.async_abort(reason="not_announce_service")
        if cfg.get("id"):
            await self.async_set_unique_id(str(cfg["id"]))
        # Already connected to this announce service (same id, or same token at
        # an old address): follow it to its current address and stop there.
        for entry in self._async_current_entries(include_ignore=False):
            same = (cfg.get("id") and entry.unique_id == str(cfg["id"])) or \
                entry.data.get(CONF_BEARER_TOKEN) == token or entry.data.get(CONF_ADDON_URL) == url
            if same:
                new = {**entry.data, CONF_ADDON_URL: url, CONF_BEARER_TOKEN: token}
                if new != dict(entry.data) or (cfg.get("id") and not entry.unique_id):
                    self.hass.config_entries.async_update_entry(
                        entry, data=new, unique_id=str(cfg["id"]) if cfg.get("id") else entry.unique_id)
                    self.hass.async_create_task(self.hass.config_entries.async_reload(entry.entry_id))
                return self.async_abort(reason="already_configured")
        self._found = {"url": url, "token": token, "name": str(cfg.get("name") or "Ctrlable Hardware Manager")}
        self.context["title_placeholders"] = {"name": self._found["name"]}
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(self, user_input: dict | None = None) -> FlowResult:
        found = self._found or {}
        if user_input is None:
            return self.async_show_form(step_id="hassio_confirm",
                                        description_placeholders={"name": found.get("name", ""),
                                                                  "url": found.get("url", "")})
        olds = takeover.waiting(self.hass)
        if olds:
            # The old integration is still set up: carry it over, at the address
            # and with the token the Hardware Manager just gave.
            return await self._take_over(olds[0], found["url"], found["token"])
        client = AddonApiClient(found["url"], found["token"])
        try:
            await client.get_health()
        except (CannotConnectError, InvalidAuthError):
            return self.async_abort(reason="cannot_connect")
        return self.async_create_entry(title=_title(found["url"]),
                                       data={CONF_ADDON_URL: found["url"],
                                             CONF_BEARER_TOKEN: found["token"],
                                             CONF_SATELLITES: ""})

    async def async_step_user(
        self, user_input: dict | None = None
    ) -> FlowResult:
        if user_input is None and takeover.waiting(self.hass):
            return await self.async_step_takeover()
        # No single-instance guard. A second entry is how one room migrates to a
        # different streamer while the rest stay put: the new entry names just
        # that satellite, the original keeps an empty list and answers for
        # everything else. Duplicate URLs are still refused below, since two
        # entries pointing at the same streamer is a mistake rather than a
        # migration.
        for existing in self._async_current_entries():
            if user_input and existing.data.get(CONF_ADDON_URL) == user_input.get(
                CONF_ADDON_URL
            ):
                return self.async_abort(reason="already_configured")

        errors: dict[str, str] = {}
        if user_input is not None:
            client = AddonApiClient(
                user_input[CONF_ADDON_URL], user_input[CONF_BEARER_TOKEN]
            )
            try:
                await client.get_health()
            except CannotConnectError:
                errors["base"] = "cannot_connect"
            except InvalidAuthError:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected error during config flow")
                errors["base"] = "unknown"
            else:
                sats = user_input.get(CONF_SATELLITES, "").strip()
                return self.async_create_entry(
                    title=_title(user_input[CONF_ADDON_URL], sats),
                    data=user_input,
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_ADDON_URL, default=_default_addon_url(self.hass)): str,
                vol.Required(CONF_BEARER_TOKEN): str,
                # Comma-separated satellite ids this streamer serves. LEAVE EMPTY
                # for "all satellites" -- that is the normal single-streamer case.
                vol.Optional(CONF_SATELLITES, default=""): str,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return CtrlableAnnounceOptionsFlow(config_entry)


class CtrlableAnnounceOptionsFlow(OptionsFlow):
    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(self, user_input: dict | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            client = AddonApiClient(
                user_input[CONF_ADDON_URL], user_input[CONF_BEARER_TOKEN]
            )
            try:
                await client.get_health()
            except CannotConnectError:
                errors["base"] = "cannot_connect"
            except InvalidAuthError:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected error in options flow")
                errors["base"] = "unknown"
            else:
                self.hass.config_entries.async_update_entry(
                    self._config_entry,
                    # The satellites too: the form shows the field, and leaving
                    # it out turned a one-room entry into the catch-all entry
                    # whenever someone saved its options.
                    # And everything else the entry carries (taken_over_from,
                    # whether the old sensor id is kept), or saving the
                    # options would quietly drop it.
                    data={
                        **self._config_entry.data,
                        CONF_OLD_SENSOR_ID: bool(user_input.get(
                            CONF_OLD_SENSOR_ID, self._config_entry.data.get(CONF_OLD_SENSOR_ID))),
                        CONF_ADDON_URL: user_input[CONF_ADDON_URL],
                        CONF_BEARER_TOKEN: user_input[CONF_BEARER_TOKEN],
                        CONF_SATELLITES: (user_input.get(CONF_SATELLITES) or "").strip(),
                    },
                )
                return self.async_create_entry(title="", data={})

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_ADDON_URL,
                    default=self._config_entry.data.get(CONF_ADDON_URL, ""),
                ): str,
                vol.Required(
                    CONF_BEARER_TOKEN,
                    default=self._config_entry.data.get(CONF_BEARER_TOKEN, ""),
                ): str,
                vol.Optional(
                    CONF_SATELLITES,
                    default=self._config_entry.data.get(CONF_SATELLITES, ""),
                ): str,
                vol.Optional(
                    CONF_OLD_SENSOR_ID,
                    default=bool(self._config_entry.data.get(CONF_OLD_SENSOR_ID)),
                ): bool,
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
        )
