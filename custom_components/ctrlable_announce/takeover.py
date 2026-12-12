"""Taking over from Ctrlable Snapcast TTS, this integration's name until 0.2.0.

The integration was renamed (domain ctrlable_snapcast_tts -> ctrlable_announce)
because it stopped being about Snapcast: it announces on Sonos speakers, the
audio host's voice bus and Squeezebox Radios too. A new domain is a new
integration to Ctrlable Pro, so a site's existing entry has to be carried over,
and carried over WITHOUT changing a single entity id:

  * every ESPHome satellite subscribes to exactly ``sensor.snapcast_announcing``
    (it broke once when that became ``_2``: answers held "responding" for 25 s
    and wake words were ignored meanwhile);
  * automations, scripts and Studio routines name the ``*_announcements``
    players and the per-satellite ``binary_sensor.*_announcing`` entities.

How: the flow that takes an old entry over (``snapshot``) records its entities
-- id, area, the person's own name/icon, whether hidden or disabled, and
every option (Assist exposure, where we last placed it) -- then removes the old entry, which frees those ids. The new entry's
setup (``restore``) re-creates each registry entry under the new integration
with the same entity id BEFORE its platforms add any entity, so each entity
lands on its old id instead of a fresh one.

Unique ids that embedded the old entry's id (the announcing sensors) are
rewritten to the new entry's id; the announcement players' ids
(``announce_<target>``) never had one.
"""
from __future__ import annotations

import logging
from typing import Any

from .const import DOMAIN, OLD_DOMAIN

_LOGGER = logging.getLogger(__name__)

TAKEOVER = "takeover"          # entry.data key: {"from": old entry id, "entities": [...]}
TAKEN_FROM = "taken_over_from"  # entry.data key kept afterwards, for the record


def _value(x):
    """An enum (disabled_by, hidden_by) as its stored string."""
    return getattr(x, "value", x)


def snapshot(ent_reg, old_entry_id: str) -> list[dict[str, Any]]:
    """The old entry's entities, as much as must survive the move."""
    out = []
    for ent in list(ent_reg.entities.values()):
        if ent.config_entry_id != old_entry_id or ent.platform != OLD_DOMAIN:
            continue
        out.append({
            "entity_id": ent.entity_id,
            "unique_id": ent.unique_id,
            "area_id": ent.area_id,
            "name": ent.name,
            "icon": ent.icon,
            "disabled_by": _value(ent.disabled_by),
            "hidden_by": _value(ent.hidden_by),
            # ALL of them: "conversation" says whether Assist may use the entity,
            # and our own "area_placed" is what stops a player being moved back
            # over the area a person chose (media_player.place_in_area).
            "options": {(DOMAIN if k == OLD_DOMAIN else k): dict(v)
                        for k, v in (ent.options or {}).items() if isinstance(v, dict)},
        })
    return out


def entry_data(old, entities: list[dict[str, Any]], url: str | None = None,
               token: str | None = None) -> dict[str, Any]:
    """The new entry's data: the old connection (or a newer one the Hardware
    Manager just announced), and the entities to put back."""
    from .const import CONF_ADDON_URL, CONF_BEARER_TOKEN, CONF_SATELLITES
    return {
        CONF_ADDON_URL: url or old.data.get(CONF_ADDON_URL, ""),
        CONF_BEARER_TOKEN: token or old.data.get(CONF_BEARER_TOKEN, ""),
        CONF_SATELLITES: old.data.get(CONF_SATELLITES, "") or "",
        TAKEOVER: {"from": old.entry_id, "entities": entities},
    }


def new_unique_id(unique_id: str, old_entry_id: str, new_entry_id: str) -> str:
    return unique_id.replace(old_entry_id, new_entry_id) if old_entry_id else unique_id


def restore(hass, entry) -> list[str]:
    """Put the old entities back under this entry, ids unchanged. Returns the
    entity ids that could NOT be kept (an id taken meanwhile by something else).
    Runs once: the takeover record is then dropped from the entry."""
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.entity_registry import RegistryEntryDisabler, RegistryEntryHider

    job = (entry.data or {}).get(TAKEOVER)
    if not job:
        return []
    reg = er.async_get(hass)
    old_id = job.get("from") or ""
    lost: list[str] = []
    for item in job.get("entities") or []:
        entity_id = item["entity_id"]
        domain, object_id = entity_id.split(".", 1)
        uid = new_unique_id(str(item["unique_id"]), old_id, entry.entry_id)
        held = reg.async_get(entity_id)
        if held is not None and not (held.platform == DOMAIN and held.unique_id == uid):
            # Something else took the id after the old entry went. Never steal it.
            lost.append(entity_id)
            continue
        ent = reg.async_get_or_create(domain, DOMAIN, uid, suggested_object_id=object_id,
                                      config_entry=entry)
        if ent.entity_id != entity_id and reg.async_get(entity_id) is None:
            ent = reg.async_update_entity(ent.entity_id, new_entity_id=entity_id)
        if ent.entity_id != entity_id:
            lost.append(entity_id)
        changes: dict[str, Any] = {"area_id": item.get("area_id"), "name": item.get("name"),
                                   "icon": item.get("icon")}
        if item.get("disabled_by"):
            changes["disabled_by"] = RegistryEntryDisabler(item["disabled_by"])
        if item.get("hidden_by"):
            changes["hidden_by"] = RegistryEntryHider(item["hidden_by"])
        reg.async_update_entity(ent.entity_id, **changes)
        for domain_key, opts in (item.get("options") or {}).items():
            reg.async_update_entity_options(ent.entity_id, domain_key, opts)

    data = {k: v for k, v in entry.data.items() if k != TAKEOVER}
    data[TAKEN_FROM] = old_id
    hass.config_entries.async_update_entry(entry, data=data)
    if lost:
        _LOGGER.warning("ctrlable_announce: took over from Ctrlable Snapcast TTS, but these "
                        "entity ids were taken meanwhile and could not be kept: %s", lost)
    else:
        _LOGGER.info("ctrlable_announce: took over from Ctrlable Snapcast TTS; %d entities "
                     "kept their ids", len(job.get("entities") or []))
    return lost


def waiting(hass) -> list:
    """Old entries not yet taken over."""
    done = {e.data.get(TAKEN_FROM) for e in hass.config_entries.async_entries(DOMAIN)}
    done |= {(e.data.get(TAKEOVER) or {}).get("from") for e in hass.config_entries.async_entries(DOMAIN)}
    return [e for e in hass.config_entries.async_entries(OLD_DOMAIN) if e.entry_id not in done]
