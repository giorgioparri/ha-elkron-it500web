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

DEFAULT_SCAN_INTERVAL = 5
MIN_SCAN_INTERVAL = 2
MAX_SCAN_INTERVAL = 60

# A panel kept busy by the web page or the app longer than this makes the
# entities unavailable instead of showing old states as current.
STALE_AFTER = timedelta(minutes=5)

# Input types = binary sensor device classes. No default guessed from names.
INPUT_TYPES = ["opening", "door", "window", "garage_door", "motion"]
DEFAULT_INPUT_TYPE = "opening"

# Fixed, language-independent object ids.
ENTITY_PREFIX = "elkron"
