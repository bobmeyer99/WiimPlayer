# WiiM Player

Control a WiiM (LinkPlay) music streamer from your eisy: play, pause, next, previous, volume, mute, input selection, presets 1-12, play a stream URL, and see what is playing. The WiiM is found automatically on your network.

## Tested
Developed and tested against a real **WiiM Pro Plus** (firmware Linkplay 4.8), controlled from the eisy.

- Checked directly on the device during development: reading status, volume and mute, the 12 preset names, switching between Optical, Line-In, Bluetooth and Wi-Fi inputs, mute on/off, setting volume, playing a stream URL and stopping it.
- Checked by the plugin's owner on the live eisy (version 1.0.1): Play, Pause, Next, Previous and Play Preset all work.
- Not specifically confirmed: how the eisy shows the track name, and stream URLs containing `&`.
- Other WiiM models (Mini, Pro, Amp, Ultra) were not tested. HDMI, USB and coaxial inputs are not offered.

## Version 1.0.2
Documentation only: the README now records the live test results above. No code changes.

## Version 1.0.1
On the test WiiM, the first request after it has been idle can take 15 to 20 seconds to be answered (later ones take a fraction of a second). Version 1.0.0 gave up after 8 to 10 seconds, so it could fail to connect. Version 1.0.1 waits up to 30 seconds for connection checks, commands and the first reading, and up to 12 seconds for the regular 5-second checks (a check is skipped, not queued, while a command is running). With this change the plugin connected and read the WiiM's state on the test eisy.

## What you get
- Playback state (stopped / playing / paused / loading)
- Volume (0-100%) and mute
- Current input: Streaming (Wi-Fi), Line-In, Optical, Bluetooth (anything else shows as Other)
- Now Playing: track title and artist when the source provides them
- Connection: online / offline
- Commands: Play, Pause, Stop, Next, Previous, Set Volume, Set Mute, Select Input, Play Preset (1-12, listed by their real names), Play Stream URL, Query

## Finding your WiiM
The plugin searches your network for LinkPlay devices (the same family of devices WiiM uses) at startup and when you press **Discover**, and checks each address it finds by asking the device about itself. Found devices are remembered across restarts. If automatic search ever fails, enter the WiiM's IP address in the optional `wiim_ip` setting.

The way the network search reports results to a plugin is not confirmed on a real eisy; the plugin reads them defensively and logs what it receives. On the test eisy the search always reported an empty list, so automatic search has not yet been seen to find the device; the manual `wiim_ip` setting is the dependable route for now. Tip: also give the WiiM a fixed address (a DHCP reservation) in your router.

## Notes and limits
- The WiiM's local API uses HTTPS with a self-signed certificate, so the plugin does not verify that certificate. It only talks to devices on your own network.
- A WiiM that has been idle can take up to about 20 seconds to answer the first request. It is shown Offline only after 3 missed checks in a row.
- Preset names are shown in the Play Preset list. With several WiiMs the list shows the names read most recently.
- Stream URLs containing `&` may not play; this was not tested.
- Polling is every 5 seconds. Event push (UPnP) is not used.

## Setup
No setup is needed in most cases. See the settings page for the optional `wiim_ip` field.

## License Notice

This plugin's development referenced the following source(s), whose license is not on the standard permissive allowlist. Review their license terms before relying on or redistributing this plugin:

- [GitHub - keithmuller/wiim_proxy: http proxy service for wiim devices · GitHub](https://github.com/keithmuller/wiim_proxy) -- license: GPL-3.0
- [GitHub - tristanreid/wiim-control: Local web control panel for a WiiM / LinkPlay streaming amp · GitHub](https://github.com/tristanreid/wiim-control) -- license: unknown
- [GitHub - guipel/wiimremote · GitHub](https://github.com/guipel/wiimremote) -- license: NOASSERTION

See LICENSE.md for full third-party attribution.
