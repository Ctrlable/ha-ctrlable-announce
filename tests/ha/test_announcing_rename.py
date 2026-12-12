"""The shared announcing sensor is sensor.ctrlable_announcing, not snapcast.

2026-12-12, the owner: "shouldn't the sensors such as sensor.snapcast_announcing
be renamed to sensor.ctrlable_announcing ?" -- the integration is Ctrlable
Announcements now and announces on far more than Snapcast.

The catch: every ESPHome satellite flashed before the rename subscribes to
exactly sensor.snapcast_announcing (it broke once as _2: answers held
"responding" for 25 s, wake words ignored meanwhile). So:

  * the existing entity is RENAMED (same unique id, so its history goes along),
    on sites already taken over (286 PAV, entry 01M9M5N38Q6EKAYNC28JHCV915) and
    in a fresh takeover alike;
  * where the site has ESPHome satellites (Pinecrest) a hidden mirror keeps
    answering on sensor.snapcast_announcing with the same state until they are
    all reflashed, then it is switched off in the options and goes away;
  * where it has none (PAV) there is no mirror at all.

Runs real Home Assistant; only the announcement service is a stand-in.
"""
from __future__ import annotations

import pytest
from homeassistant import config_entries
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(__file__))
from test_takeover import DOMAIN, TOKEN, pav_site, service  # noqa: F401 -- fixture

NEW, OLD_ID = "sensor.ctrlable_announcing", "sensor.snapcast_announcing"
PAV_ENTRY = "01M9M5N38Q6EKAYNC28JHCV915"
SIGNAL = "ctrlable_announce_announcing_any"


def taken_over_site(hass, satellites: bool) -> MockConfigEntry:
    """A site as 0.2.0 left it: the sensor on the old id, under the new integration."""
    entry = MockConfigEntry(domain=DOMAIN, entry_id=PAV_ENTRY,
                            title="Ctrlable Announcements (http://172.16.0.191:8099)",
                            data={"addon_url": "http://172.16.0.191:8099", "bearer_token": TOKEN,
                                  "satellites": "", "taken_over_from": "01M69JA5SYAMFQMH0QR9MRS41Z"})
    entry.add_to_hass(hass)
    reg = er.async_get(hass)
    made = reg.async_get_or_create("sensor", DOMAIN, f"{PAV_ENTRY}_announcing_any",
                                   suggested_object_id="snapcast_announcing", config_entry=entry)
    assert made.entity_id == OLD_ID
    reg.async_update_entity_options(OLD_ID, "conversation", {"should_expose": False})
    if satellites:
        # Pinecrest: a voice satellite flashed with the old sensor id in its config.
        esp = MockConfigEntry(domain="esphome", entry_id="esp1", data={"host": "10.1.8.70"})
        esp.add_to_hass(hass)
        reg.async_get_or_create("assist_satellite", "esphome", "a0b1c2-assist_satellite",
                                suggested_object_id="movecall_moji_va_assist_satellite", config_entry=esp)
    return entry


async def _setup(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_pav_renames_without_a_mirror(hass, service):
    entry = taken_over_site(hass, satellites=False)
    await _setup(hass, entry)
    reg = er.async_get(hass)
    got = reg.async_get(NEW)
    assert got is not None and got.unique_id == f"{PAV_ENTRY}_announcing_any", \
        "the same registry entry, renamed (history follows the unique id)"
    assert dict(got.options.get("conversation") or {}) == {"should_expose": False}
    assert hass.states.get(NEW).attributes["friendly_name"] == "Announcing"
    assert reg.async_get(OLD_ID) is None and hass.states.get(OLD_ID) is None, "no satellites, no old id"
    # stays so across a restart-like reload
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert reg.async_get(NEW) and reg.async_get(OLD_ID) is None
    assert not [e for e in reg.entities.values() if e.platform == DOMAIN and e.entity_id.endswith("_2")]


async def test_pinecrest_keeps_the_old_id_for_its_satellites(hass, service):
    entry = taken_over_site(hass, satellites=True)
    await _setup(hass, entry)
    reg = er.async_get(hass)
    assert reg.async_get(NEW).unique_id == f"{PAV_ENTRY}_announcing_any"
    old = reg.async_get(OLD_ID)
    assert old is not None and old.platform == DOMAIN, "satellites not yet reflashed still find their sensor"
    assert old.hidden_by is not None, "the mirror is out of sight"

    # both carry the same answer, as the satellites parse it
    async_dispatcher_send(hass, SIGNAL, "movecall-moji-va", True)
    async_dispatcher_send(hass, SIGNAL, "cores3-va-e39e44", True)
    await hass.async_block_till_done()
    for eid in (NEW, OLD_ID):
        st = hass.states.get(eid)
        assert st.state == "cores3-va-e39e44,movecall-moji-va", eid
        assert st.attributes["satellites"] == ["cores3-va-e39e44", "movecall-moji-va"]
    async_dispatcher_send(hass, SIGNAL, "movecall-moji-va", False)
    async_dispatcher_send(hass, SIGNAL, "cores3-va-e39e44", False)
    await hass.async_block_till_done()
    assert hass.states.get(OLD_ID).state == "none" and hass.states.get(NEW).state == "none"

    # a reload keeps both, on the same ids
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(NEW) and hass.states.get(OLD_ID)

    # every satellite reflashed: the old id is switched off in the options
    result = await hass.config_entries.options.async_init(entry.entry_id)
    form = {k.schema if hasattr(k, "schema") else k: k for k in result["data_schema"].schema}
    assert "old_sensor_id" in form, "the options offer the old id"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "addon_url": "http://172.16.0.191:8099", "bearer_token": TOKEN, "satellites": "",
        "old_sensor_id": False})
    await hass.async_block_till_done()
    assert entry.data.get("taken_over_from") == "01M69JA5SYAMFQMH0QR9MRS41Z", "saving options keeps the rest"
    assert reg.async_get(OLD_ID) is None and hass.states.get(OLD_ID) is None
    assert hass.states.get(NEW) is not None


async def test_takeover_lands_on_the_new_id(hass, service):
    pav_site(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    reg = er.async_get(hass)
    got = reg.async_get(NEW)
    assert got is not None and got.unique_id == f"{entry.entry_id}_announcing_any"
    assert dict(got.options.get("conversation") or {}) == {"should_expose": False}
    assert reg.async_get(OLD_ID) is None, "PAV's fixture has no ESPHome satellites"


async def test_fresh_install_is_ctrlable_announcing(hass, service):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"addon_url": "http://10.0.0.5:8099", "bearer_token": TOKEN, "satellites": ""})
    await hass.async_block_till_done()
    assert hass.states.get(NEW).attributes["friendly_name"] == "Announcing"
    assert hass.states.get(OLD_ID) is None
