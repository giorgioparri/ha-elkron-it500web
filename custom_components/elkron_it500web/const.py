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
# Session always open, as the module's own web page does: changes arrive 4-5 s
# after they happen; app and web page locked out. The default.
MODE_PERSISTENT = "persistent"
# Short session every scan interval: app and web page usable in between, but
# the module only catches up with the panel while a session is open, so
# changes arrive late and short events can be missed (alarm memories are not:
# they stay until cleared on the keypad).
MODE_POLLING = "polling"
MODES = [MODE_PERSISTENT, MODE_POLLING]
DEFAULT_MODE = MODE_PERSISTENT

# Polling mode, seconds. Each reading holds the module for the session
# duration, plus up to READY_TIMEOUT in api.py (4 s) when it answers NAK.
CONF_SESSION_DURATION = "session_duration"
DEFAULT_SESSION_DURATION = 5
MIN_SESSION_DURATION = 2
MAX_SESSION_DURATION = 15
DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 10
MAX_SCAN_INTERVAL = 300
# The interval is at least this many times the session duration, so the
# module stays free most of the time.
INTERVAL_PER_DURATION = 3


def min_scan_interval(session_duration: int) -> int:
    """Shortest polling interval allowed with this session duration."""
    return max(MIN_SCAN_INTERVAL, INTERVAL_PER_DURATION * session_duration)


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

# User code: typed for each operation that needs it, never stored. Digits only,
# with a loose length check: the panel itself rejects a wrong code.
CODE_PATTERN = r"^[0-9]{4,8}$"

# Actions.
SERVICE_READ_CLOCK = "read_panel_clock"
SERVICE_SYNC_CLOCK = "sync_panel_clock"
SERVICE_GET_HISTORY = "get_history"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_CODE = "code"
ATTR_PERIOD = "period"
DEFAULT_HISTORY_PERIOD = 7

# A panel clock further than this from Home Assistant's raises a repair issue.
# It loses the time when both mains and battery are disconnected.
CLOCK_TOLERANCE = timedelta(minutes=5)
CLOCK_ISSUE = "clock_offset"
