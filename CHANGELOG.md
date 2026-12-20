# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.0] - 2026-12-20

### Added

- Actions **Get enables** and **Set enables**, with the Master code: enable and disable keys and user codes, allow or forbid remote disarm.
- Action **Enable technician**, with the Master code: lets the technician code into the keypad menu until the next code or key is used, one sent by Home Assistant included.
- Actions **Get contacts** and **Edit contact**, with the Master code: read the email addresses and phone numbers the panel notifies, and change one; its events and sectors stay as they are.
- Action **Delete contact**, with the Master code. It cannot be undone, so the first call only says what would be deleted, the same call within 30 seconds deletes it, and only when the address given is the contact's current one.
- Action **Test connection**: the module tests internet and VPN and sends a test email to every address. No code needed; no button, so a tap sends no emails.
- README: two example scripts, **Isolate alarm inputs** and **Bring alarm inputs back**, to pick inputs and type the code from a dialog.

## [0.3.0] - 2026-12-20

### Added

- Arming and disarming from the **Panel** entity with the user code, typed each time and never stored. **Away** arms every sector; **Home**, **Night**, **Vacation** and **Custom** arm the sectors you choose in the new **Arming modes** options page (a mode left empty is not offered).
- One alarm panel entity per sector, to arm a sector on top of the armed ones or disarm it alone.
- Arming only adds sectors: going to a mode with fewer sectors asks you to disarm first.
- With inputs open and not isolated, the first arming request lists them and the same request within 30 seconds arms. A sector with auto-inhibition then isolates them; one without it may raise an alarm.
- Actions **Arm** (by mode or by sectors, with an option to arm at once with open inputs, for automations), **Isolate inputs** and **Bring inputs back** (inputs chosen as entities, armed sectors included).
- New **Sector types** options page: each sector sensor follows its inputs (motion, opening, or safety when mixed) or takes the type you choose.
- Sector sensors list their inputs in the `input_numbers` and `inputs` attributes.

### Changed

- Sector sensors are no longer always shown as openings: a sector of motion detectors now reads Detected/Clear. Open the options to choose another type.
- The Panel state shows the matching mode (Home, Night, Vacation, Custom) and Arming/Disarming while a command is on its way, instead of only disarmed, partly armed and fully armed.

### Fixed

- Entities no longer turn unavailable for a second or two after each command, history reading or clock action: the module answers "not ready" briefly then, and the integration now waits for it.
- When the module stops answering or keeps answering "not ready", the last states are kept for up to 30 seconds while a new session is opened, instead of every entity turning unavailable at once.

## [0.2.0] - 2026-12-19

### Added

- Actions that use the user code, typed for each call and never stored: **Read panel clock**, **Synchronise panel clock** (to Home Assistant's local time) and **Get event history** (last 1, 7, 30, 90 or 365 days, returned as a response). An accepted code can add a "valid code" entry to the panel's history; a wrong code is never retried.
- Diagnostic sensors **Panel clock** and **Clock offset**, updated by those actions and kept across restarts.
- A repair when the panel clock is more than 5 minutes off: it asks for the user code and sets the clock. The panel loses its time when both mains and battery are disconnected.
- The clock synchronisation writes the clock a second time when the panel moves it right after the first write, as its automatic daylight saving does after a reset.

### Changed

- Requires Home Assistant 2026.9 or later. On an older version, update Home Assistant first or stay on 0.1.2.

### Fixed

- Polling mode: the **Release the module** switch left over from persistent mode is removed instead of staying unavailable.

## [0.1.2] - 2026-12-10

### Added

- French and German translations of the setup pages, options and entity names. Home Assistant picks them up from its own language setting: nothing to do.

## [0.1.1] - 2026-12-09

### Changed

- The integration is now called **Elkron IT500WEB**, in Home Assistant and in the Marketplace, so it can no longer be mistaken for another Elkron MP500 integration with the same name. Existing setups keep working and their entries keep the names they already have: nothing to do.

## [0.1.0] - 2026-12-09

### Added

- First release: read-only integration for Elkron MP500 alarm panels (MP500/4, MP500/8, MP500/16; UMP500/x in France) through the IT500WEB network module, using its local web interface only — no cloud, no Hi-Connect. Tested on MP500/8 with panel software 01.10 and IT500WEB firmware 2.0.170615.
- Setup from the UI with the web page username and password (not the panel codes); only a hash of the password is stored. The module is identified by its MAC address.
- Setup pages to rename every input and sector and to choose each input's type (generic opening, door, window, garage door, motion detector); nothing is guessed from the names.
- Options with the same pages, plus a reread of the panel structure after the installer changes inputs or sectors.
- Persistent session mode, the default and recommended one: Home Assistant stays logged in and changes arrive within 4–5 seconds; the Elkron app and the web page cannot log in meanwhile. It reconnects by itself and logs out when Home Assistant stops.
- Release the module switch (persistent mode only): frees the module for 5 minutes so the Elkron app or the web page can be used, then reconnects by itself.
- Polling mode, not recommended: a short session at every reading (2–15 s, default 5 s) with an interval of 10–300 s and at least three times the session duration; the app stays usable between readings, but changes arrive late and short events can be missed.
- One binary sensor per input, with alarm, tamper, exclusion and sector membership as attributes, and one per sector, with its armed state.
- Panel entity showing disarmed, partly armed or fully armed from the armed sectors; it offers no arm or disarm actions yet.
- Alarm memory, Tamper and Fault sensors, listing the panel's entries (device, name, description, panel time) as attributes.
- Panel event entity firing `alarm`, `tamper` or `fault` for every new entry in the panel's lists, for use in automations.
- Session busy diagnostic sensor, on while the Elkron app, the web page or Hi-Connect holds the module's only session; states are kept for up to 5 minutes while the module is busy, then become unavailable.
- English and Italian translations of the setup pages and entity names.

[Unreleased]: https://github.com/giorgioparri/ha-elkron-it500web/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/giorgioparri/ha-elkron-it500web/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/giorgioparri/ha-elkron-it500web/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/giorgioparri/ha-elkron-it500web/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/giorgioparri/ha-elkron-it500web/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/giorgioparri/ha-elkron-it500web/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/giorgioparri/ha-elkron-it500web/releases/tag/v0.1.0
