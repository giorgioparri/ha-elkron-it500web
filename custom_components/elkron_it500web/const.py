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
CONF_SECTORS = "sectors"  # {"<number>": {"name": str, "class": str}}
# Sectors armed by each partial mode of the alarm panel entity; a mode with no
# sectors is not offered. Away always arms every sector. Armed sectors that
# match no mode show as custom bypass too.
CONF_ARM_MODES = "arm_modes"  # {"home": [numbers], "night": [...], "vacation": [...], ...}
ARM_MODES = ["home", "night", "vacation", "custom"]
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
# A module that answers NAK for longer than the client waits, or does not answer
# at all: the last states are kept this long while a new session is opened,
# then the entities become unavailable. Shorter than STALE_AFTER: a module that
# does not answer is not one that someone else is using.
STALE_AFTER_ERROR = timedelta(seconds=30)

# Input types = binary sensor device classes. No default guessed from names.
INPUT_TYPES = ["opening", "door", "window", "garage_door", "motion"]
DEFAULT_INPUT_TYPE = "opening"
# Sector device classes: the input types, plus safety ("unsafe"/"safe") for a
# sector that mixes contacts and motion detectors. When none is chosen, the
# sector's inputs decide (model.default_sector_class).
SECTOR_CLASSES = [*INPUT_TYPES, "safety"]

# Fixed, language-independent object ids.
ENTITY_PREFIX = "elkron"

# User code: typed for each operation that needs it, never stored. Digits only,
# with a loose length check: the panel itself rejects a wrong code.
CODE_PATTERN = r"^[0-9]{4,8}$"

# Actions.
SERVICE_READ_CLOCK = "read_panel_clock"
SERVICE_SYNC_CLOCK = "sync_panel_clock"
SERVICE_GET_HISTORY = "get_history"
SERVICE_ARM = "arm"
SERVICE_EXCLUDE = "exclude_inputs"
SERVICE_INCLUDE = "include_inputs"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_CODE = "code"
ATTR_PERIOD = "period"
DEFAULT_HISTORY_PERIOD = 7
ATTR_MODE = "mode"
ATTR_SECTORS = "sectors"
ATTR_INPUTS = "inputs"
ATTR_ALLOW_OPEN = "allow_open_inputs"
ARM_SERVICE_MODES = ["away", *ARM_MODES]
SERVICE_GET_ENABLES = "get_enables"
SERVICE_SET_ENABLES = "set_enables"
SERVICE_GET_CONTACTS = "get_contacts"
SERVICE_EDIT_CONTACT = "edit_contact"
SERVICE_DELETE_CONTACT = "delete_contact"
SERVICE_TEST_CONNECTION = "test_connection"
SERVICE_ENABLE_TECHNICIAN = "enable_technician"
ATTR_ENABLE_KEYS = "enable_keys"
ATTR_DISABLE_KEYS = "disable_keys"
ATTR_ENABLE_USERS = "enable_users"
ATTR_DISABLE_USERS = "disable_users"
ATTR_REMOTE_DISARM = "remote_disarm"  # "allow" or "forbid"; left out: unchanged
REMOTE_DISARM_ALLOW = "allow"
REMOTE_DISARM_FORBID = "forbid"
ATTR_KIND = "kind"  # contact kind: email, voice, sms
ATTR_NUMBER = "number"  # contact number, unique within its kind
ATTR_ADDRESS = "address"

# Arming with inputs open (and not isolated) in the sectors to arm needs the
# same request again within this time: the first one only lists them. A panel
# with auto-inhibition then isolates them; one without it may raise an alarm.
CONFIRM_OPEN_WITHIN = timedelta(seconds=30)
# Deleting a contact needs the same request again within this time: the first
# one sends nothing. A deleted contact can only be added back from Hi-Connect.
CONFIRM_DELETE_WITHIN = timedelta(seconds=30)
# Right after an input is isolated the module reports it open and in alarm for
# up to about 1.5 s: input readings are held this long after every command.
HOLD_INPUTS_AFTER_COMMAND = timedelta(seconds=3)
# The armed sectors show up 0.3-4 s after the panel accepted the command; the
# entity reports arming/disarming meanwhile, for at most this long.
TRANSITION_TIMEOUT = timedelta(seconds=15)

# A panel clock further than this from Home Assistant's raises a repair issue.
# It loses the time when both mains and battery are disconnected.
CLOCK_TOLERANCE = timedelta(minutes=5)
CLOCK_ISSUE = "clock_offset"
