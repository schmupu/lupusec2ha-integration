# Changelog

## 0.9.3

- A lock no longer shows "locked" for about 10 seconds after the door has been opened from Home Assistant or Apple Home. It now goes from "unlocking" straight to "unlocked", as it already did after unlocking.
- "Connectivity" now also shows "disconnected" when the panel reports that it cannot control a device, for example a lamp that has been removed but is still listed in the panel. Until now only the signal strength counted, and the panel keeps its last value. The device's other entities stay available, so it can still be tried.
- New: a [table](docs/ZUORDNUNG.md) (in German) of which value of the panel ends up in which entity.

## 0.9.2

- Shutters can be moved to a position, for example 50 %. Home Assistant now shows the position the panel reports, also after the shutter was moved with a wall switch or the Lupus app. Up to 0.9.1 it showed the last command.
- Shutters are now tested on a real panel: up, down and stop. A relay that reports no position works as before, without the position slider.

## 0.9.1

- **Changed, please check:** "Night" is now Home 1 of the panel and "Home" is Home 2, as on the panel's keypad. Up to 0.9.0 the two were swapped, so arming "Night" in Home Assistant or Apple Home armed Home 2. Check which sensors each mode of your panel watches, and any automation that uses "Home" or "Night". The add-on still has the old assignment.
- Dimmers other than Philips Hue are now tested on a real panel: switching, brightness and quick toggling. Only shutters remain untested.

## 0.9.0

First version with a number, meant for the move from the add-on [lupusec2ha](https://github.com/schmupu/lupusec2ha). Version 1.0 follows once it has proven itself in everyday use.

- Talks to the panel directly, over HTTP or HTTPS: no MQTT broker, no add-on.
- Sensors for all device types the add-on knows.
- Controls switches, lights, shutters, thermostats with their temperature offset, IR remote buttons, Nuki locks and the alarm. Locks and alarm are off until you allow them in the options.
- Optional alarm code, checked by Home Assistant and stored as a salted hash.
- Moves the add-on's entities to the integration and back. Entity ids, history, areas, labels and names stay, and so do rooms and scenes in Apple Home.
- User interface in English and German.

**Not tested on a real panel yet:** shutters, and dimmers other than Philips Hue.

**Good to know:** names that you did not set yourself come from the integration's translation after the move, in German for example "Kontakt" instead of "Contact". Check voice assistants and dashboards that use names.
