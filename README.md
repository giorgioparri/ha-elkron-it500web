<p align="center">
  <img src="https://raw.githubusercontent.com/giorgioparri/ha-elkron-it500web/HEAD/images/logo.png" alt="Elkron IT500WEB" width="320">
</p>

# Elkron IT500WEB for Home Assistant

[![GitHub Release](https://img.shields.io/github/v/release/giorgioparri/ha-elkron-it500web?include_prereleases&sort=semver)](https://github.com/giorgioparri/ha-elkron-it500web/releases)
[![HACS Default](https://img.shields.io/badge/HACS-Default-orange.svg)](https://github.com/hacs/integration)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.3%2B-41BDF5.svg)](https://www.home-assistant.io/)
[![Validate](https://img.shields.io/github/actions/workflow/status/giorgioparri/ha-elkron-it500web/validate.yml?branch=main&label=validate)](https://github.com/giorgioparri/ha-elkron-it500web/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/giorgioparri/ha-elkron-it500web)](https://github.com/giorgioparri/ha-elkron-it500web/blob/main/LICENSE)

[![Open your Home Assistant instance and open this repository inside HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=giorgioparri&repository=ha-elkron-it500web&category=integration)

A Home Assistant integration for **Elkron MP500** alarm panels fitted with the **IT500WEB** network module. It talks to the module's own local web interface: no cloud, no Elkron account, no Hi-Connect.

- One binary sensor per input and per sector, with alarm, tamper and exclusion details.
- The panel state (disarmed, partly armed, fully armed) from the armed sectors.
- Alarm memory, tamper and fault sensors, read from the lists the panel keeps.
- An event entity that fires on every new alarm, tamper or fault, ready for automations.
- With the user code, typed each time and never stored: read and set the panel clock, and read the panel's event history.

Arming and disarming are **not supported yet**.

> [!NOTE]
> This is an unofficial project. It is not affiliated with, endorsed or supported by Elkron or Urmet. Elkron, Urmet and Hi-Connect are trademarks of their respective owners.

## Contents

- [Compatibility](#compatibility)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Reading modes](#reading-modes)
- [Entities](#entities)
- [Actions with the user code](#actions-with-the-user-code)
- [Automation example](#automation-example)
- [Known limitations](#known-limitations)
- [Troubleshooting](#troubleshooting)
- [License](#license)

## Compatibility

The IT500WEB module serves the same web interface on every panel of the MP500 family, so all of them are expected to work:

| Panel | Sold as | Status |
|---|---|---|
| Elkron MP500/8 | MP500/8 (Italy), UMP500/8 (France, Urmet France) | **Tested**: panel software 01.10, IT500WEB firmware it500web 2.0.170615 |
| Elkron MP500/4 | MP500/4, UMP500/4 | Expected to work, not tested |
| Elkron MP500/16 | MP500/16, UMP500/16 | Expected to work, not tested |

If you run it on a variant or firmware that is not listed, please add a comment to the [compatibility reports](https://github.com/giorgioparri/ha-elkron-it500web/issues/2) issue, whether it works or not.

## Requirements

- Home Assistant 2026.3 or later.
- An IT500WEB module installed on the panel and configured, so that its web page opens from a browser.
- **Network reach.** The module only answers devices on its own network (subnet/VLAN). Home Assistant must sit on that network, or be routed to it in a way the module accepts. If the web page opens from a computer next to Home Assistant but the integration cannot connect, this is the first thing to check.
- **The web page credentials**: the username and password you use to log in to the module's web page. These are *not* the panel codes (User, Master, Technician) you type on the keypad: reading the panel needs no code. A few actions ask for the user code each time they run; see [Actions with the user code](#actions-with-the-user-code).

Only a hash of the password is stored in Home Assistant, in the form the module expects; the password itself is never saved. The module speaks plain HTTP, as its web page does: keep it on a network you trust.

## Installation

### From the Marketplace (Home Assistant 2026.11 or later)

Since Home Assistant 2026.11 HACS is built in, as the Marketplace.

1. Open **Settings → Marketplace**, search for **Elkron IT500WEB** and open its page, or use the **Open in HACS** button above.
2. Choose **Install**. If Home Assistant needs a restart, a repair says so.

### With HACS (Home Assistant 2026.3 to 2026.10)

1. In HACS search for **Elkron IT500WEB** and download it, or use the **Open in HACS** button above.
2. Restart Home Assistant.

If the search does not find it, add the repository by hand: in the Marketplace choose **Add from link** and paste `https://github.com/giorgioparri/ha-elkron-it500web`; in HACS open the menu (⋮), choose **Custom repositories** and add the same address with type **Integration**.

### Manual

1. Download `elkron_it500web.zip` from the [latest release](https://github.com/giorgioparri/ha-elkron-it500web/releases/latest).
2. Unpack it into `config/custom_components/elkron_it500web/` (the folder must contain `manifest.json` directly).
3. Restart Home Assistant.

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=elkron_it500web)

Or go to **Settings → Devices & services → Add integration** and search for **Elkron IT500WEB**.

The module accepts **one session at a time**: close its web page and the Elkron app before you start, or setup stops with "The module is in use".

The setup goes through these pages:

1. **Connection**: host (IP address or name of the module), web page username and password.
2. **Reading mode**: persistent session or polling, see [Reading modes](#reading-modes).
3. **Polling settings** (polling only): session duration and reading interval.
4. **Input names**: each field shows the input number and the name stored in the panel. Change them as you want them in Home Assistant.
5. **Input types**: generic opening, door, window, garage door or motion detector. The type sets the icon and the wording of the state (open/closed, detected/clear). Nothing is guessed from the names: every input starts as a generic opening.
6. **Sector names**: as for the inputs.

The module is identified by its MAC address, so the same module cannot be added twice.

### Options

**Settings → Devices & services → Elkron IT500WEB → Configure** opens the same pages: reading mode, polling settings, names, types and sector names. The first page also offers **Read the structure from the panel again**: use it after the installer has added, removed or renamed inputs or sectors. In polling mode the module must be free for the reread to succeed.

If the web page password changes, Home Assistant shows a re-authentication request on the integration and asks for the new password only; the rest of the configuration is kept.

## Reading modes

The IT500WEB module allows a single session, shared by everyone who connects to it: Home Assistant, the Elkron app, the module's web page and Hi-Connect. There are two ways to share it, and they trade freshness against access for the others.

### Persistent session (default, recommended)

Home Assistant stays logged in, as the module's own web page does while it is open, reads the states every second and keeps the session alive.

- ✅ Changes reach Home Assistant **4–5 seconds** after they happen on the panel.
- ✅ Short events are caught too: the states are read every second, and the module stays in step with the panel while the session is open.
- ✅ Elkron's own email and app notifications keep arriving normally (verified with arming and disarming).
- ✅ If the module drops the session, Home Assistant reconnects by itself; when someone else holds the module, it retries every 10 seconds.
- ✅ When Home Assistant stops or the integration is unloaded, it logs out, so the module is free immediately.
- ❌ While Home Assistant is connected, **the Elkron app and the web page cannot log in**.

To use the app or the web page, turn on the **Release the module** switch: Home Assistant logs out and stays away for **5 minutes**, then reconnects by itself. Turn the switch off to reconnect earlier. While released, the states keep their last value for up to 5 minutes and then become unavailable.

### Polling (not recommended)

Home Assistant logs in at every reading, keeps the session open for a short time, reads, and logs out. The module is free between readings.

| Setting | Range | Default |
|---|---|---|
| Session duration | 2–15 s | 5 s |
| Reading interval | 10–300 s, and at least 3 × the session duration | 30 s |

Each reading keeps the module busy for the session duration, plus up to 4 seconds when the module is slow to answer.

- ✅ The Elkron app and the web page can be used between readings.
- ❌ **The module only catches up with the panel while a session is open.** A change that happens while nobody is connected is not reflected until a session has been open for a few seconds, so it often shows up one reading late, sometimes more. Below 5 seconds of session, such changes are frequently missed altogether.
- ❌ **Short events can be missed entirely**: a door opened and closed between two readings may never be seen.
- ✅ Alarm memories are not lost: the panel keeps them until they are cleared on the keypad, so the Alarm memory sensor and the Panel event still report them, late.

Choose polling only if you need the app or the web page to be available at any moment and can accept late, incomplete input states.

## Entities

All entities belong to one device, **Elkron**, with the panel model and the module firmware. Entity IDs are fixed and language independent (`elkron_…`); the names come from the configuration and can be changed in Home Assistant as usual.

### Inputs and sectors

| Entity | Example ID | State |
|---|---|---|
| One binary sensor per input | `binary_sensor.elkron_input_01` | On when the contact is open or the detector detects; device class from the chosen type |
| One binary sensor per sector | `binary_sensor.elkron_sector_1` | On when any input of the sector is open |

Input attributes:

| Attribute | Meaning |
|---|---|
| `input_number` | Input number on the panel |
| `panel_name` | Name stored in the panel |
| `alarm` | The input is in alarm |
| `tamper` | The input reports a tamper |
| `excluded` | The input is excluded (bypassed) |
| `sectors` | Sectors the input belongs to |

Sector attributes: `sector_number`, `panel_name`, `armed` (the sector is armed), and `alarm`, `tamper`, `excluded` (true when any of its inputs is).

### Panel

`alarm_control_panel.elkron_panel` shows the arming state, worked out from the armed sectors with the same rule the module's web page uses:

| Armed sectors | State |
|---|---|
| None | Disarmed |
| Some | Armed custom bypass (partly armed) |
| All | Armed away |

Attributes: `armed_sectors` (list of sector numbers) and `armed_level` (raw value reported by the module, for diagnosis). The entity is read only: it offers no arm or disarm actions.

### Alarm memory, tamper, fault

| Entity | Source | On when |
|---|---|---|
| `binary_sensor.elkron_alarm_memory` | Alarm list of the panel (category 2) | The panel holds at least one alarm in memory |
| `binary_sensor.elkron_tamper` | Same list, category 1 | The panel reports at least one tamper |
| `binary_sensor.elkron_fault` | Fault flag of the panel | The panel reports a fault |

Each has an `entries` attribute listing what the panel reports, one item per entry:

| Field | Meaning |
|---|---|
| `device_type` | `0` the panel itself, `1` an input, other values for other devices |
| `number` | Device number (for example the input number) |
| `name` | Device name |
| `description` | The panel's description of the entry, in the language set on the module |
| `panel_time` | Time of the entry according to the panel clock (ISO 8601) |

Alarm memories and tampers stay listed until they are cleared on the keypad.

### Diagnostics and controls

| Entity | Notes |
|---|---|
| `binary_sensor.elkron_session_busy` | Diagnostic. On while someone else (app, web page, Hi-Connect) holds the module's only session. Always available. |
| `switch.elkron_release` | **Release the module**, persistent mode only. See [Persistent session](#persistent-session-default-recommended). |
| `sensor.elkron_panel_clock` | Diagnostic. The panel clock at the last reading made with the user code, attribute `read_at`. Unknown until the first reading; kept across restarts. |
| `sensor.elkron_clock_offset` | Diagnostic. Panel clock minus Home Assistant's clock at that reading, in seconds (negative: the panel is behind). |

### Panel event

`event.elkron_panel_event` fires once for every **new** entry in the panel's lists. Event types:

| Event type | Fires when |
|---|---|
| `alarm` | A new alarm appears in the alarm memory |
| `tamper` | A new tamper appears |
| `fault` | A new fault appears |

The event data carries the same fields as an `entries` item: `device_type`, `number`, `name`, `description`, `panel_time`. An entry that leaves the list and comes back fires again, and so does a new alarm on the same input (it has a new panel time).

## Actions with the user code

The panel clock and the event history are only served after the **user code** is typed, as on the module's web page: the same code you type on the keypad (the Master code on most installations). The integration asks for it in each action and **never stores it**: it is sent once to the module, the operation runs, then Home Assistant logs out and reconnects without it, so it never stays connected at that level.

| Action | What it does |
|---|---|
| `elkron_it500web.read_panel_clock` | Reads the panel clock and updates the two clock sensors. Optional response: `panel_clock`, `clock_offset`. |
| `elkron_it500web.sync_panel_clock` | Sets the panel clock to Home Assistant's local time, reads it back and updates the sensors. Optional response as above. |
| `elkron_it500web.get_history` | Returns the panel's event history for the last 1, 7, 30, 90 or 365 days (default 7), newest first, together with the clock fields. Takes 15–20 seconds. |

Every action takes the integration entry (`config_entry_id`) and the `code`. Entries come in the panel's log order, newest first, not sorted by date. Each `get_history` entry has `panel_time`, `description` (in the module's language), `category` (`0` fault, `1` tamper, `2` alarm, `3` information), `device_type`, `device`, `name`, `user`, `source` and `sectors`.

Good to know:

- **An accepted code can add a "valid code" entry** to the panel's own history, as when it is typed on the web page. Not every code shows up there.
- **A wrong code is sent once and never retried.** After several wrong codes the panel locks the access for a while; the action says for how long.
- **Persistent mode**: during an action the states pause for a couple of seconds while Home Assistant reconnects.
- **A code written in a script or automation is stored there.** The integration keeps none, but Home Assistant keeps whatever you put in your own YAML.
- **Developer tools remember the code.** The Actions page keeps in the browser what you last typed for each action, the code included. Clear the field after use, or use the repair below.
- **The panel follows daylight saving time by itself** when the installer enabled it. After a reset it believes it is summer, so right after a clock write in winter it moves its clock back by an hour (forward in the opposite case). The synchronisation reads the clock back and, when it moved, writes it once more. From the keypad or the web page, set the time twice.

**Wrong panel clock.** When a reading finds the panel clock more than 5 minutes away from Home Assistant's, a repair appears in **Settings → System → Repairs**. Opening it asks for the user code and sets the panel clock; the repair goes away once the clock is right. The panel loses its time when both mains and battery are disconnected. While the clock is wrong, the history period is counted from the wrong date: recent events show up only with a long period (365 days).

## Automation example

A notification for every new alarm, with the name of the input that triggered it. Replace `notify.mobile_app_your_phone` with your own notify action.

```yaml
automation:
  - alias: "Elkron: notify new alarm"
    triggers:
      - trigger: state
        entity_id: event.elkron_panel_event
    conditions:
      - condition: template
        value_template: >
          {{ trigger.to_state.attributes.event_type == 'alarm' }}
    actions:
      - action: notify.mobile_app_your_phone
        data:
          title: "Alarm"
          message: >
            {{ trigger.to_state.attributes.name }}
            (input {{ trigger.to_state.attributes.number }}):
            {{ trigger.to_state.attributes.description }}
```

Remove the condition, or change it to `'tamper'` or `'fault'`, to be notified of the other event types.

## Known limitations

- **One session at a time.** The module has a single session, shared by Home Assistant, the Elkron app, the web page and Hi-Connect. See [Reading modes](#reading-modes) for how each mode deals with it.
- **No arming yet.** Arming and disarming are not supported yet. The only change the integration makes to the panel is setting its clock, when you ask for it.
- **Entries present at startup fire no event.** When Home Assistant starts, the entries already in the panel's lists are taken as known: the Alarm memory, Tamper and Fault sensors report them, but the Panel event does not fire for them.
- **`panel_time` comes from the panel clock**, which may be wrong: the panel goes back to a factory date when both mains and battery are disconnected. Use the time of the Home Assistant event when the exact moment matters, and [set the clock](#actions-with-the-user-code) when it is wrong.
- **Descriptions are in the module's language.** The `description` fields come from the module as they are, in the language set on the IT500WEB.
- **Interface languages.** The setup pages and entity names are translated into English, French, German and Italian. Home Assistant falls back to English for any other language.

## Troubleshooting

### Debug logging

On **Settings → Devices & services → Elkron IT500WEB**, choose **Enable debug logging**, reproduce the problem, then disable it to download the log. Or add this to `configuration.yaml` and restart:

```yaml
logger:
  default: warning
  logs:
    custom_components.elkron_it500web: debug
```

Remove credentials and addresses before attaching a log to an issue.

### "Session busy" is on

Someone else holds the module's only session: the Elkron app, the web page in a browser tab, or Hi-Connect. Close it. In persistent mode Home Assistant retries every 10 seconds and takes the session back as soon as it is free; in polling mode it skips readings until then. If the module stays busy for more than 5 minutes, the input and panel entities become unavailable rather than showing old states as current.

### The module stays locked

A session that is not logged out (a browser closed without logging out, Home Assistant killed instead of stopped) keeps the module locked until the module drops it, after about **2 minutes** without activity. Wait for that time and try again; no restart is needed.

To use the app or the web page while Home Assistant runs in persistent mode, use the **Release the module** switch rather than disabling the integration.

### The module is restarting

While the IT500WEB restarts it answers HTTP 503. The integration treats this as "busy" and retries, so a restart of the module shows up as Session busy for a while and needs no action.

### Cannot connect

Check that the module's web page opens from a device on the same network as Home Assistant, and that Home Assistant really is on the module's network: the module ignores requests from other networks.

### User code refused

The actions take the code you type on the keypad, not the web page password. After several wrong codes the panel locks the access for the time the error message gives: wait for it before trying again.

### Username or password refused

Use the web page credentials, not the keypad codes. If you changed the web page password, Home Assistant asks for the new one through re-authentication.

## License

[![License](https://img.shields.io/github/license/giorgioparri/ha-elkron-it500web)](https://github.com/giorgioparri/ha-elkron-it500web/blob/main/LICENSE)

This project is released under the [GNU General Public License v3.0 or later](https://github.com/giorgioparri/ha-elkron-it500web/blob/main/LICENSE).
