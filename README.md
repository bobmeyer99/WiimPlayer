# WiiM Player

Control a WiiM (LinkPlay) music streamer from your eisy: play, pause, next, previous, volume, mute, input selection, presets 1-12, play a stream URL, and see what is playing (title, artist and album). The WiiM is found automatically on your network, and found again if its address changes.

## Tested
Developed and tested against a real **WiiM Pro Plus** (firmware Linkplay 4.8), controlled from the eisy.

- Checked directly on the device during development: reading status, volume and mute, the 12 preset names, switching between Optical, Line-In, Bluetooth and Wi-Fi inputs, mute on/off, setting volume, playing a stream URL and stopping it.
- Checked by the plugin's owner on the live eisy (version 1.0.1): Play, Pause, Next, Previous and Play Preset all work.
- Checked by the plugin's owner on the live eisy: the WiiM node's own "Now Playing" line shows only "Playing" or "Nothing", never the song name (the eisy screen shows the label of the value, not the text sent with it). That is why version 1.1.0 added the separate Now Playing node.
- Checked on the live eisy with version 1.1.0: the system refused to create the Now Playing node (see Version 1.1.1), so it never appeared.
- Checked on the live eisy with version 1.1.1: the Now Playing node appeared next to the WiiM node, and its Title and Artist lines showed the song that was playing. Two faults were seen: an "&" in the artist showed as "&amp;amp;", and Playback showed "Stopped" while music was playing. Version 1.1.2 changes both; it has not yet been confirmed on the live eisy.
- Not yet confirmed on the live eisy: that the labels refresh when the song changes (skipping a track), the Album line, and stream URLs containing `&`.
- Other WiiM models (Mini, Pro, Amp, Ultra) were not tested. HDMI, USB and coaxial inputs are not offered.
- Version 1.0.3 (finding a WiiM again after its address changes) is covered by automated tests with simulated devices. It had not yet been confirmed on the live eisy when this version was written.

## Version 1.1.2
Fixes two faults seen on the live eisy with 1.1.1.
- **"&" showed as "&amp;amp;".** The plugin sent a plain "&" and the screen showed it as web-page code, so something between the plugin and the screen escapes it. The Title, Artist and Album lines now replace "&" with "and" (so "SZA & KG" shows as "SZA and KG"), and "<" and ">" with parentheses. Other characters are unchanged. This only affects the text shown on the Now Playing node.
- **Playback showed "Stopped" while playing.** The first Playback value was sent before the system had finished saving the new node (its log said "No record was found for an update"), so it was lost, and the plugin then thought it had already been sent. The Now Playing node now sends Playback again on each of its first 3 status reads (about 15 seconds), after which it sends it only when it changes.
- Covered by automated tests with simulated devices. Not yet confirmed on the live eisy.

## Version 1.1.1
Fixes the Now Playing node not appearing. In 1.1.0 the node was created as a child of the WiiM node, and on the test eisy the system refused it (the log shows the add-node request answered with HTTP status 400, and every later update to that node then failed with "not found"). From 1.1.1 the Now Playing node is created under the plugin's controller, the same way the WiiM node itself is (and the way other published plugins attach their device nodes), so it appears next to the WiiM node. The system's log does not state why it refused the node; this was the most likely reason, and on the live eisy the node was then accepted.
- Titles, artists and albums that the WiiM sends with web-page codes (for example `&amp;`) are now turned back into plain text (`&`) when read.

## Version 1.1.0
New **Now Playing** node for each WiiM, with four lines: Playback, Title, Artist and Album. (It did not appear on the test eisy in 1.1.0; see Version 1.1.1.)
- The eisy screen shows the label belonging to a value, not free text. So each of Title, Artist and Album has two label slots; when the song changes, the plugin writes the new text into the slot that is not in use (it resends that line's label list to the system), then switches the line to that slot. Switching between two slots makes sure the screen sees a real change every time.
- A line shows "None" when the WiiM reports nothing for it. Title and artist come only from some sources (streaming services, internet radio that sends them); Line-In and Optical give little or nothing. Album is shown when the source sends it.
- Programs can test the node's Playback line (Playing, Paused, Stopped); they cannot read the text of the title, artist or album.
- The existing WiiM node and all its commands are unchanged.
- The text is cut to 100 characters.

## Version 1.0.3
Self-recovery when the WiiM's network address changes. On the test eisy the WiiM moved from one address to another while the plugin kept polling the old one, so it stayed Offline; the system's own network search returned an empty list every time, so nothing found it again.
- After 3 missed checks the plugin shows a banner naming the WiiM and the address it last used, then looks for that same WiiM, matched by its hardware (MAC) address, and moves the existing node to the new address. No duplicate node is created.
- It first asks the system to search again, rotating through three spellings of the service name (`_linkplay._tcp`, `linkplay`, `_linkplay`) and remembering the one that gets a real answer (the log says which). It is not known which spelling the system expects, so this is a trial.
- If that finds nothing, it checks the addresses on the same /24 home network(s) as the eisy and the saved WiiM (192.168.x.1 to .254): a quick connection test on port 443, then a `getStatusEx` request to anything that answers. This happens at most once every 5 minutes and only while a WiiM is missing. Nothing leaves your network.
- The **Discover** button, and a first start where nothing was found, use the same scan.
- Limits: the scan assumes a /24 network (254 addresses); a WiiM that is asleep or off at that moment is missed and tried again at the next attempt.

## Version 1.0.2
Documentation only: the README records the live test results above. No code changes.

## Version 1.0.1
On the test WiiM, the first request after it has been idle can take 15 to 20 seconds to be answered (later ones take a fraction of a second). Version 1.0.0 gave up after 8 to 10 seconds, so it could fail to connect. Version 1.0.1 waits up to 30 seconds for connection checks, commands and the first reading, and up to 12 seconds for the regular 5-second checks (a check is skipped, not queued, while a command is running). With this change the plugin connected and read the WiiM's state on the test eisy.

## What you get
- Playback state (stopped / playing / paused / loading)
- Volume (0-100%) and mute
- Current input: Streaming (Wi-Fi), Line-In, Optical, Bluetooth (anything else shows as Other)
- Now Playing (on the WiiM node): Playing or Nothing
- Now Playing node: Playback, Title, Artist and Album
- Connection: online / offline
- Commands: Play, Pause, Stop, Next, Previous, Set Volume, Set Mute, Select Input, Play Preset (1-12, listed by their real names), Play Stream URL, Query

## Finding your WiiM
The plugin asks the system to search your network for LinkPlay devices (the same family of devices WiiM uses) at startup and when you press **Discover**, and checks each address it finds by asking the device about itself. Found devices are remembered across restarts. If that search finds nothing, the plugin scans your own /24 network as described under Version 1.0.3. You can also enter the WiiM's IP address in the optional `wiim_ip` setting.

The way the network search reports results to a plugin is not confirmed on a real eisy; the plugin reads them defensively and logs what it receives. On the test eisy the search reported an empty list every time, even though a separate search from the eisy found the WiiM straight away. Tip: also give the WiiM a fixed address (a DHCP reservation) in your router.

## Notes and limits
- The WiiM's local API uses HTTPS with a self-signed certificate, so the plugin does not verify that certificate. It only talks to devices on your own network.
- A WiiM that has been idle can take up to about 20 seconds to answer the first request. It is shown Offline only after 3 missed checks in a row.
- Preset names are shown in the Play Preset list. With several WiiMs the list shows the names read most recently.
- The Title, Artist and Album labels are shared by every WiiM in the plugin, so with two or more WiiMs they could show each other's songs. The Now Playing node is built and meant for a single WiiM.
- On the Now Playing node, "&" is shown as "and", and "<" and ">" as parentheses (see Version 1.1.2).
- Stream URLs containing `&` may not play; this was not tested.
- Polling is every 5 seconds. Event push (UPnP) is not used.

## Setup
No setup is needed in most cases. See the settings page for the optional `wiim_ip` field.

## License Notice

This plugin's development referenced the following source(s), whose license is not on the standard permissive allowlist. Review their license terms before relying on or redistributing this plugin:

- [GitHub - keithmuller/wiim_proxy: http proxy service for wiim devices · GitHub](https://github.com/keithmuller/wiim_proxy) -- license: GPL-3.0
- [GitHub - tristanreid/wiim-control: Local web control panel for a WiiM / LinkPlay streaming amp · GitHub](https://github.com/tristanreid/wiim-control) -- license: unknown
- [GitHub - guipel/wiimremote · GitHub](https://github.com/guipel/wiimremote) -- license: NOASSERTION
- [Now playing: support WiiM streamers · Issue #10 · NightOwl-Labs/open-zone · GitHub](https://github.com/NightOwl-Labs/open-zone/issues/10) -- license: unknown
- [udi-presenceUnifi-nodeserver/unifi_poly.py at main · UniversalDevicesInc-PG3/udi-presenceUnifi-nodeserver · GitHub](https://github.com/UniversalDevicesInc-PG3/udi-presenceUnifi-nodeserver/blob/main/unifi_poly.py) -- license: GPL-3.0
- [udi-somfy-poly/somfy-urts-poly.py at master · PG3Plugins/udi-somfy-poly · GitHub](https://github.com/UniversalDevicesInc-PG3/udi-somfy-poly/blob/master/somfy-urts-poly.py) -- license: unknown

See LICENSE.md for full third-party attribution.
