"""Constants for the Elkron IT500WEB integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "elkron_it500web"

# Config entry data (the password is stored only as the md5(md5()) the panel expects).
CONF_PASSWORD_HASH = "password_hash"
CONF_MODEL = "model"  # cmodel from /sys/info.cgi
CONF_FIRMWARE = "firmware"  # cver from /sys/info.cgi

# Config entry options.
CONF_INPUTS = "inputs"  # {"<number>": {"name": str, "type": str}}
CONF_SECTORS = "sectors"  # {"<number>": {"name": str}}
CONF_REREAD = "reread_structure"

# How Home Assistant reads the module.
CONF_MODE = "mode"
MODE_POLLING = "polling"  # short session every scan interval; app and web usable
MODE_PERSISTENT = "persistent"  # session always open: live states, app and web locked out
MODES = [MODE_POLLING, MODE_PERSISTENT]
DEFAULT_MODE = MODE_POLLING

# Polling mode (seconds). Each reading holds the module for about one second,
# up to READY_TIMEOUT in api.py (4 s) when the module is slow to answer.
DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 10
MAX_SCAN_INTERVAL = 300

# Persistent mode.
PERSISTENT_INTERVAL = timedelta(seconds=1)  # reads inside the open session
KEEP_ALIVE_EVERY = timedelta(seconds=60)  # the module drops idle sessions after 120 s
RECONNECT_EVERY = timedelta(seconds=10)  # while someone else holds the module
RELEASE_FOR = timedelta(minutes=5)  # "Release the module" switch

# A panel kept busy by the web page or the app longer than this makes the
# entities unavailable instead of showing old states as current.
STALE_AFTER = timedelta(minutes=5)

# Input types = binary sensor device classes. No default guessed from names.
INPUT_TYPES = ["opening", "door", "window", "garage_door", "motion"]
DEFAULT_INPUT_TYPE = "opening"

# Fixed, language-independent object ids.
ENTITY_PREFIX = "elkron"
