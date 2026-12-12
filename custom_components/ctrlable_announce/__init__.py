"""Ctrlable Announcements (formerly Ctrlable Snapcast TTS)."""
from __future__ import annotations

import logging
from functools import partial

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_STATE_CHANGED
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later

from .api import AddonApiClient
from . import roster, takeover, voice_status
from .const import CONF_ADDON_URL, CONF_BEARER_TOKEN, CONF_SATELLITES, DOMAIN, OLD_DOMAIN, PLATFORMS
from .services import (
    ANNOUNCE_SCHEMA,
    CHIME_SCHEMA,
    HOLD_SCHEMA,
    RELEASE_SCHEMA,
    SET_MAPPING_SCHEMA,
    STOP_SCHEMA,
    handle_announce,
    handle_chime,
    handle_hold,
    handle_release,
    handle_set_mapping,
    handle_stop,
)

_LOGGER = logging.getLogger(__name__)

async def _describe_old_names(hass: HomeAssistant) -> None:
    """Describe the old name's actions from our own services.yaml.

    Without a description HA looks for ctrlable_snapcast_tts/services.yaml --
    an integration no longer installed -- and logs "Failed to load services.yaml"
    every time the action list is built (Developer tools, automation editor)."""
    from pathlib import Path  # noqa: PLC0415

    from homeassistant.helpers.service import async_set_service_schema  # noqa: PLC0415
    from homeassistant.util.yaml import load_yaml  # noqa: PLC0415

    path = str(Path(__file__).parent / "services.yaml")
    try:
        described = await hass.async_add_executor_job(load_yaml, path) or {}
    except Exception:  # noqa: BLE001 -- a description is never worth failing setup
        _LOGGER.debug("ctrlable_announce: could not read %s", path, exc_info=True)
        described = {}
    for name, _handler, _schema in SERVICES:
        d = dict(described.get(name) or {})
        d["name"] = f"{d.get('name') or name} (old name)"
        d["description"] = (f"{d.get('description') or ''} Same as ctrlable_announce.{name}; "
                            "this name is kept from before the integration became "
                            "Ctrlable Announcements.").strip()
        async_set_service_schema(hass, OLD_DOMAIN, name, d)


SERVICES = (
    ("announce", handle_announce, ANNOUNCE_SCHEMA),
    ("chime", handle_chime, CHIME_SCHEMA),
    ("hold", handle_hold, HOLD_SCHEMA),
    ("release", handle_release, RELEASE_SCHEMA),
    ("stop", handle_stop, STOP_SCHEMA),
    ("set_mapping", handle_set_mapping, SET_MAPPING_SCHEMA),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = AddonApiClient(
        entry.data[CONF_ADDON_URL],
        entry.data[CONF_BEARER_TOKEN],
    )

    # Which satellites this entry answers for. Empty means "all of them", so an
    # existing single-entry install keeps behaving exactly as it did.
    satellites = tuple(
        s.strip() for s in entry.data.get(CONF_SATELLITES, "").split(",") if s.strip()
    )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "client": client,
        "satellites": satellites,
    }

    # Taken over from Ctrlable Snapcast TTS: its entities back on their own ids,
    # BEFORE the platforms add any (takeover.py).
    takeover.restore(hass, entry)

    # The old name's data, for callers that still look there (Studio before it
    # knew the new name). Only when nothing of the old integration holds it.
    if not hass.data.get(OLD_DOMAIN):
        hass.data[OLD_DOMAIN] = hass.data[DOMAIN]

    for domain in (DOMAIN, OLD_DOMAIN):
        # The old name's actions keep answering, so automations and satellites
        # that call ctrlable_snapcast_tts.announce do not break -- unless the old
        # integration itself is still loaded and holds them.
        if domain == OLD_DOMAIN and hass.services.has_service(OLD_DOMAIN, "announce"):
            continue
        for name, handler, schema in SERVICES:
            hass.services.async_register(domain, name, partial(handler, hass), schema=schema)
        if domain == OLD_DOMAIN:
            await _describe_old_names(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Push the satellite roster once HA has finished starting, then whenever the
    # entity registry changes. Deferred to EVENT_HOMEASSISTANT_STARTED because at
    # setup time the ESPHome entities may not be registered yet -- pushing then
    # would send a roster missing exactly the satellites we care about.
    async def _push_roster(_event=None) -> None:
        await roster.push(hass, client)

    if hass.state == CoreState.running:
        entry.async_create_background_task(hass, _push_roster(), "ctrlable_roster_push")
    else:
        # A run-once listener removes itself when it fires; removing it again
        # on unload logs "Unable to remove unknown job listener" on every
        # reload after startup (seen 2026-10-22). Remove it only if unfired.
        fired = [False]

        async def _on_started(_event=None) -> None:
            fired[0] = True
            await _push_roster()

        remove_started = hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _on_started)
        entry.async_on_unload(lambda: None if fired[0] else remove_started())

    # Re-push when the roster's CONTENT changes, which is not the same thing as
    # the roster's MEMBERSHIP changing.
    #
    # An earlier version listened only for create/remove, with a comment claiming
    # only add/remove could change the roster. That was wrong: the roster carries
    # `name` and `area`, and both change under action="update". So assigning a
    # room to a satellite in HA updated nothing here until the next HA restart --
    # the panel kept showing the old room, or none, and looked simply broken.
    #
    # Area is the more common case and the worse one, because it is usually set
    # on the DEVICE, not the entity. That fires the DEVICE registry event only,
    # so an entity-registry listener alone would never see the change that people
    # actually make. Both registries are watched.
    #
    # Debounced: renaming a device can emit several events, and each push is a
    # full roster POST. The delay is short enough to feel immediate.
    push_timer: list = [None]

    @callback
    def _schedule_push() -> None:
        if push_timer[0] is not None:
            push_timer[0]()
            push_timer[0] = None

        @callback
        def _fire(_now) -> None:
            push_timer[0] = None
            entry.async_create_background_task(hass, _push_roster(), "ctrlable_roster_push")

        push_timer[0] = async_call_later(hass, 2, _fire)

    entry.async_on_unload(lambda: push_timer[0] and push_timer[0]())

    @callback
    def _entity_registry_changed(event) -> None:
        if roster.entity_event_affects_roster(
            event.data.get("action"),
            event.data.get("entity_id", ""),
            event.data.get("changes"),
        ):
            _schedule_push()

    @callback
    def _device_registry_changed(event) -> None:
        if not roster.device_event_affects_roster(
            event.data.get("action"), event.data.get("changes")
        ):
            return
        # Only if this device actually carries a satellite -- most devices do not,
        # and a full roster POST per unrelated device rename is not free.
        dev_id = event.data.get("device_id")
        if not dev_id:
            return
        ent_reg = er.async_get(hass)
        for ent in ent_reg.entities.values():
            if ent.device_id == dev_id and ent.entity_id.startswith("assist_satellite."):
                _schedule_push()
                return

    @callback
    def _state_changed(event) -> None:
        old = event.data.get("old_state")
        new = event.data.get("new_state")
        if roster.state_event_affects_roster(
            event.data.get("entity_id", ""),
            old.state if old else None,
            new.state if new else None,
        ):
            _schedule_push()

    entry.async_on_unload(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _entity_registry_changed)
    )
    entry.async_on_unload(
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _device_registry_changed)
    )
    # Availability only -- see state_event_affects_roster for why this is not a
    # listener on every state change.
    entry.async_on_unload(
        hass.bus.async_listen(EVENT_STATE_CHANGED, _state_changed)
    )

    # Voice status for the room's screens (voice_status.py). Once per HA, not
    # per entry: with two entries every status would go out twice. Its own key,
    # not under hass.data[DOMAIN], whose values the services read as entries.
    voice_key = f"{DOMAIN}_voice_entry"
    if not hass.data.get(voice_key):
        hass.data[voice_key] = entry.entry_id
        voice_status.async_setup(hass, entry, client)

        def _forget_voice() -> None:
            if hass.data.get(voice_key) == entry.entry_id:
                hass.data.pop(voice_key, None)

        entry.async_on_unload(_forget_voice)

    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    hass.data[DOMAIN].pop(entry.entry_id, None)
    if not hass.data[DOMAIN]:
        for name, _handler, _schema in SERVICES:
            hass.services.async_remove(DOMAIN, name)
        if hass.data.get(OLD_DOMAIN) is hass.data[DOMAIN]:
            # The aliases are ours only while the old data slot points at us.
            for name, _handler, _schema in SERVICES:
                hass.services.async_remove(OLD_DOMAIN, name)
            hass.data.pop(OLD_DOMAIN, None)
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
