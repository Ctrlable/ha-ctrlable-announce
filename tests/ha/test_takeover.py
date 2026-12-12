"""Ctrlable Announcements takes over Ctrlable Snapcast TTS without changing an id.

0.2.0 renamed the integration (ctrlable_snapcast_tts -> ctrlable_announce). A
site's existing entry must move over with every entity on the SAME entity id:
the ESPHome satellites subscribe to exactly one announcing sensor id (it broke
once as _2: answers held "responding" for 25 s, wake words ignored meanwhile),
and automations, scripts and Studio name the *_announcements players.

The old entities are 286 PAV's, as its registry held them on 2026-12-11
(tests/fixtures/pav_old_registry_20261211.json): three Sonos announcement
players the owner moved to "Equipment" / "Back Office" themselves, each with
Assist exposure and the area the service first placed it in. A satellite's
announcing sensor (Pinecrest has them, PAV does not) is added: its unique id
carries the old entry's id.

Runs real Home Assistant; only the announcement service is a stand-in.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN, OLD = "ctrlable_announce", "ctrlable_snapcast_tts"
PAV = json.loads((Path(__file__).parents[1] / "fixtures" / "pav_old_registry_20261211.json").read_text())
TOKEN = "test-token-not-real"
SAT = "xvf3800-1-75357c"


class FakeService:
    """The announcement service on the Hardware Manager, as the integration sees it."""
    calls: list = []

    def __init__(self, url, token):
        self._url, self.token = url, token

    async def get_health(self):
        return {"status": "ok"}

    async def get_clients(self):
        return [{"id": "sonos-rincon-38420b89dd3a01400", "name": "AV Rack Announcement", "enabled": True, "area_id": "av_rack"},
                {"id": "sonos-rincon-38420bd4040401400", "name": "Sonos ARC Announcement", "enabled": True, "area_id": "sonos_arc"},
                {"id": "sonos-rincon-542a1b56c54c01400", "name": "Ron Office Announcement", "enabled": True, "area_id": "ron_office"}]

    async def get_voicebus(self):
        return {}

    async def get_mappings(self):
        return [{"satellite_id": SAT}]

    async def push_satellites(self, satellites):
        return {}

    async def push_voice(self, status):
        return {}

    async def announce(self, client_id, url, source_host, volume=None):
        FakeService.calls.append(("announce", self._url, client_id, url))
        return {"ok": True}

    async def announce_multi(self, ids, url, source_host, volume=None, volumes=None):
        FakeService.calls.append(("announce_multi", self._url, tuple(ids), url))
        return [{"client_id": i, "ok": True} for i in ids]


@pytest.fixture
def service():
    import custom_components.ctrlable_announce.config_flow  # noqa: F401 -- patchable before HA loads it
    FakeService.calls = []
    with patch("custom_components.ctrlable_announce.AddonApiClient", FakeService), \
         patch("custom_components.ctrlable_announce.config_flow.AddonApiClient", FakeService):
        yield FakeService


def pav_site(hass) -> MockConfigEntry:
    """286 PAV before the rename: the old entry and its entities, the areas they're in."""
    areas = ar.async_get(hass)
    for name in ("Showroom Equitments", "Back Office", "AV Rack", "Sonos ARC", "Ron Office"):
        areas.async_get_or_create(name)
    old = MockConfigEntry(domain=OLD, entry_id=PAV["old_entry_id"], title=PAV["old_title"],
                          data={"addon_url": PAV["old_data"]["addon_url"], "bearer_token": TOKEN,
                                "satellites": PAV["old_data"]["satellites"]})
    old.add_to_hass(hass)
    reg = er.async_get(hass)
    ents = PAV["entities"] + [{
        "entity_id": f"binary_sensor.{SAT.replace('-', '_')}_announcing",
        "unique_id": f"{PAV['old_entry_id']}_{SAT}_announcing", "area_id": None,
        "name": "Dining satellite answering", "icon": None, "disabled_by": None, "hidden_by": "user",
        "options": {}}]
    for e in ents:
        domain, object_id = e["entity_id"].split(".", 1)
        made = reg.async_get_or_create(domain, OLD, e["unique_id"], suggested_object_id=object_id, config_entry=old)
        assert made.entity_id == e["entity_id"]
        reg.async_update_entity(made.entity_id, area_id=e["area_id"], name=e["name"],
                                hidden_by=er.RegistryEntryHider(e["hidden_by"]) if e["hidden_by"] else None)
        for k, v in (e["options"] or {}).items():
            reg.async_update_entity_options(made.entity_id, k, v)
    return old


def check_taken_over(hass, new_entry):
    reg = er.async_get(hass)
    assert hass.config_entries.async_entries(OLD) == [], "the old entry is gone"
    assert new_entry.data.get("taken_over_from") == PAV["old_entry_id"] and "takeover" not in new_entry.data
    for e in PAV["entities"]:
        # The shared sensor alone moves on, to sensor.ctrlable_announcing (0.2.0,
        # test_announcing_rename.py); PAV has no satellites still needing the old id.
        got = reg.async_get(e["entity_id"].replace("sensor.snapcast_", "sensor.ctrlable_"))
        assert got is not None, f"{e['entity_id']} kept its id"
        assert got.platform == DOMAIN and got.config_entry_id == new_entry.entry_id
        assert got.area_id == e["area_id"], f"{e['entity_id']}: the area the owner chose, not the one first given"
        assert got.unique_id == e["unique_id"].replace(PAV["old_entry_id"], new_entry.entry_id)
        want = {(DOMAIN if k == OLD else k): v for k, v in e["options"].items()}
        for k, v in want.items():
            assert dict(got.options.get(k) or {}) == v, f"{e['entity_id']}: option {k} kept"
    sat = reg.async_get(f"binary_sensor.{SAT.replace('-', '_')}_announcing")
    assert sat and sat.name == "Dining satellite answering" and sat.hidden_by == er.RegistryEntryHider.USER
    assert sat.unique_id == f"{new_entry.entry_id}_{SAT}_announcing"
    # nothing came up on a fresh id beside the old one
    ours = sorted(x.entity_id for x in reg.entities.values() if x.platform == DOMAIN)
    assert not [x for x in ours if x.endswith("_2")], ours
    # and the entities are live on those ids
    assert hass.states.get("sensor.ctrlable_announcing") is not None
    assert hass.states.get("sensor.ctrlable_announcing").attributes.get("friendly_name") == "Announcing"
    assert reg.async_get("sensor.snapcast_announcing") is None
    for p in ("av_rack", "sonos_arc", "ron_office"):
        assert hass.states.get(f"media_player.{p}_announcements") is not None
        assert reg.async_get(f"media_player.{p}_announcements").area_id in ("showroom_equitments", "back_office"), \
            "setup did not move a player back over the owner's area"


async def test_user_flow_takes_over_pav(hass, service):
    pav_site(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "takeover"
    assert "172.16.0.191:8099" in result["description_placeholders"]["found"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert entry.data["addon_url"] == "http://172.16.0.191:8099" and entry.data["bearer_token"] == TOKEN
    check_taken_over(hass, entry)

    # the old name's action still answers, and goes to the same service
    assert hass.services.has_service(OLD, "announce") and hass.services.has_service(DOMAIN, "announce")
    await hass.services.async_call(OLD, "announce", {"url": "http://x/bell.mp3",
                                                     "target_snapclient_ids": ["sonos-rincon-38420b89dd3a01400"]},
                                   blocking=True)
    assert ("announce", "http://172.16.0.191:8099", "sonos-rincon-38420b89dd3a01400", "http://x/bell.mp3") in service.calls
    assert hass.data[OLD] is hass.data[DOMAIN], "callers that look under the old name find the client"

    # the action list (Developer tools, the automation editor) describes the old
    # names too, without looking for an integration that is no longer installed
    # (on 286 PAV that logged "Failed to load services.yaml" on every page load)
    # HA reads services.yaml only for actions missing from this cache
    # (helpers/service.py async_get_all_descriptions).
    from homeassistant.helpers.service import SERVICE_DESCRIPTION_CACHE
    from homeassistant.util.yaml import load_yaml
    ours = load_yaml(str(Path(__file__).parents[2] / "custom_components" / DOMAIN / "services.yaml"))
    cache = hass.data.get(SERVICE_DESCRIPTION_CACHE, {})
    for name in hass.services.async_services()[OLD]:
        got = cache.get((OLD, name))
        assert got is not None, f"{OLD}.{name} has no description, so HA looks for {OLD}/services.yaml"
        assert got["fields"] == ours[name].get("fields", {})
        assert "Ctrlable Announcements" in got["description"]

    # after a restart-like reload nothing moves
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    check_taken_over(hass, entry)


async def test_import_takes_over(hass, service):
    """What Studio starts: an import naming the old entry."""
    pav_site(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_IMPORT}, data={"takeover": PAV["old_entry_id"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    check_taken_over(hass, hass.config_entries.async_entries(DOMAIN)[0])
    again = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_IMPORT}, data={"takeover": PAV["old_entry_id"]})
    assert again["type"] is FlowResultType.ABORT and again["reason"] == "nothing_to_take_over"


async def test_discovery_takes_over_at_the_new_address(hass, service):
    """The Hardware Manager announces itself while the old entry is still set up."""
    pav_site(hass)
    info = HassioServiceInfo(config={"url": "http://172.16.0.200:8099", "token": TOKEN, "id": "hm-109",
                                     "name": "Ctrlable Hardware Manager"},
                             name="Ctrlable Hardware Manager Proxy", slug="e47a7b52_ctrlable_hardware_manager_proxy",
                             uuid="x")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_HASSIO}, data=info)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "hassio_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.data["addon_url"] == "http://172.16.0.200:8099"
    check_taken_over(hass, entry)


async def test_discovery_follows_a_moved_manager(hass, service):
    """CT 109 gets its address from DHCP: a new address is followed, not a second entry."""
    entry = MockConfigEntry(domain=DOMAIN, title="Ctrlable Announcements (http://172.16.0.191:8099)",
                            data={"addon_url": "http://172.16.0.191:8099", "bearer_token": TOKEN, "satellites": ""})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    info = HassioServiceInfo(config={"url": "http://172.16.0.205:8099", "token": TOKEN, "id": "hm-109"},
                             name="Ctrlable Hardware Manager Proxy", slug="e47a7b52_ctrlable_hardware_manager_proxy",
                             uuid="x")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_HASSIO}, data=info)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"
    await hass.async_block_till_done()
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert entry.data["addon_url"] == "http://172.16.0.205:8099" and entry.unique_id == "hm-109"


async def test_fresh_install_names_the_sensor_for_satellites(hass, service):
    """No old setup: the sensor is "Announcing" on the id every satellite's
    config names, sensor.ctrlable_announcing."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"addon_url": "http://10.0.0.5:8099", "bearer_token": TOKEN, "satellites": ""})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Ctrlable Announcements (http://10.0.0.5:8099)"
    await hass.async_block_till_done()
    st = hass.states.get("sensor.ctrlable_announcing")
    assert st is not None and st.attributes["friendly_name"] == "Announcing"
    assert hass.services.has_service(OLD, "announce")
