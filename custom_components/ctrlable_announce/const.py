"""Constants for Ctrlable Announcements."""
from __future__ import annotations

DOMAIN = "ctrlable_announce"
# The name this integration had until 0.2.0. Its config entries are taken over
# (takeover.py), and its actions still answer, so nothing that calls them breaks.
OLD_DOMAIN = "ctrlable_snapcast_tts"

CONF_ADDON_URL = "addon_url"
CONF_BEARER_TOKEN = "bearer_token"
# Which satellites this entry serves. EMPTY MEANS "all of them" -- that is what
# makes a single existing entry keep behaving exactly as before, and it is why
# migrating one room at a time is possible: a second entry claims just that
# room's satellite id while the first keeps everything else.
CONF_SATELLITES = "satellites"

# The shared announcing sensor (sensor.py). Its id was sensor.snapcast_announcing
# until 0.2.0; satellites flashed before then still subscribe to that one, so a
# site that has ESPHome satellites keeps a hidden mirror on it until they are
# reflashed (entry.data[CONF_OLD_SENSOR_ID], switched off in the options).
ANNOUNCING_SENSOR = "sensor.ctrlable_announcing"
OLD_ANNOUNCING_SENSOR = "sensor.snapcast_announcing"
CONF_OLD_SENSOR_ID = "old_sensor_id"

DEFAULT_ADDON_URL = "http://localhost:8099"

SCHEMA_VERSION = 1

EVENT_ANNOUNCED = f"{DOMAIN}_announced"

PLATFORMS = ["binary_sensor", "sensor", "media_player"]

# Per-satellite announcing state. Dispatcher rather than the event bus because
# entities need a direct callback, and ESPHome can only mirror entity state --
# it cannot subscribe to HA events, which is the whole reason the binary_sensor
# platform exists.
SIGNAL_ANNOUNCING = f"{DOMAIN}_announcing_{{}}"
# Fan-out for the SHARED announcing sensor. Carries (satellite_id, bool) rather
# than being keyed per satellite, so one entity can track them all -- see
# sensor.py for why a shared entity exists at all.
SIGNAL_ANNOUNCING_ANY = f"{DOMAIN}_announcing_any"
SIGNAL_NEW_SATELLITE = f"{DOMAIN}_new_satellite"
