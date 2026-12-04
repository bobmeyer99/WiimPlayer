## 2026-11-26T17:59:31.800125+00:00

Initial build: WiiM (LinkPlay) streamer control over the local HTTPS API. mDNS auto-discovery (_linkplay._tcp, each candidate verified with getStatusEx) plus optional wiim_ip setting. Transport, volume, mute, input, presets 1-12 (live names), play URL, track display. Live-tested on a WiiM Pro Plus: status reads, input switching, play URL, mute, volume.

Sources consulted: Nest - Bindings, Get Started  |  Device Access  |  Google for Developers, Authorize an Account  |  Device Access  |  Google for Developers, Google Nest - Home Assistant, Device Access  |  Google for Developers, google-sdm-api/README.md at master · dkilgore90/google-sdm-api · GitHub (Apache-2.0), Nest Thermostat + Home Assistant: Matter & SDM Setup, Google Nest Smart Device Management API — Docs, Pricing & OpenAPI, Trying Google Nest API with Postman and Python, Release v0.2.3 (MIT), anyone tested door unlock/lock via Acuralink app? - AcuraZine - Acura Enthusiast Community, Remote start via AcuraLink - AcuraZine - Acura Enthusiast Community, AcuraLink App - App Store, Features AcuraLink® Is a subscription-based service that provides convenient, Acuralink - Remote Start Issues - AcuraZine - Acura Enthusiast Community, Release v0.2.0 (MIT), Start Your Acura RDX with Phone? Unlock Help & Q&A Guide, AcuraLink: Plans, Pricing and Acura Connected Technologies - Élégance Acura, GitHub - denwilliams/wiim-mqtt: Send commands and receive status updates to WiiM Minis via MQTT · GitHub (MIT), WiiM HTTP API List, GitHub - keithmuller/wiim_proxy: http proxy service for wiim devices · GitHub (GPL-3.0), GitHub - openhoat/wiim-hub: Self-hosted hub for LinkPlay-based WiiM devices on the local network · GitHub (MIT), GitHub - tristanreid/wiim-control: Local web control panel for a WiiM / LinkPlay streaming amp · GitHub, GitHub - guipel/wiimremote · GitHub (NOASSERTION), wiim2mqtt/ROADMAP.md at master · hobbyquaker/wiim2mqtt · GitHub (MIT), pywiim/docs/testing/CURL_HTTPAPI.md at main · mjcumming/pywiim · GitHub (MIT), WiiM WiiM Transport Control control commands · AI4AV, WiiM HTTP API Command List for Using Your Browser as a Remote, HTTP API for WiiM Mini 1. Introduction 2. Open API list, Version 1.2 HTTP API for WiiM PRODUCTS 1. Introduction 1.1. API format It, One Volume Knob to Rule Them All: Reverse-Engineering My WiiM Amp · tristancode, Wiim AMP switch mode API Optical, Automation with Home Assistant, [Bug]: Audio Pro A10 MKII - Line In/AUX source switching doesn't work (mode 60) · Issue #187 · mjcumming/wiim · GitHub

## 2026-11-26T18:22:31.180880+00:00

1.0.1: the WiiM can stall 15-20 s on the first request after idle, so the 8-10 s timeouts made every connection attempt fail. Raised waits to 30 s for device checks/commands/first read, 12 s for regular polls; regular polls are skipped (not queued) while a command or refresh is running. No profile or command changes.

## 2026-11-26T19:28:14.256757+00:00

1.0.2: documentation-only. README now records the owner's live test on a real WiiM Pro Plus: Play, Pause, Next, Previous and Play Preset all work. No code, profile or command changes.

## 2026-11-28T13:45:01.998722+00:00

1.0.3: self-recovery. A WiiM that stops answering (3 misses) now raises a banner and is looked for again by MAC: first the platform search (rotating service-name spellings, remembering the one that works), then a throttled (5 min) /24 scan (TCP 443 then getStatusEx). The existing node is moved to the new address; no duplicate. Discover and a first start with nothing found use the scan too. Cause: on the test eisy the WiiM moved .149 -> .154 and the platform bonjour search returned [] every time. No profile or command changes.

Sources consulted: pywiim/docs/user/DISCOVERY.md at main · mjcumming/pywiim · GitHub (MIT), Now playing: support WiiM streamers · Issue #10 · NightOwl-Labs/open-zone · GitHub, feat: LinkPlay integration (WiiM, Arylic, Audio Pro...) by guim31 · Pull Request #1 · guim31/gladys-linkplay · GitHub (Apache-2.0), Release v1.0.1 · guim31/gladys-linkplay · GitHub (Apache-2.0), Is there websocket api documentation for WiiM Pro?, WiiM Amp device "on other networks"? Any way to resolve on Unifi..., App option for fixed IP devices on another network

## 2026-12-04T02:14:51.996880+00:00

1.1.0: new child node "Now Playing" (nodedef wiim_nowplaying) under each WiiM with Playback, Title, Artist and Album. The eisy screen shows only the editor's label for a value (the existing Now Playing line shows just "Playing"), so each text line has two label slots (1 and 2); on a song change the new text is written into the unused slot via updateJsonProfile, then the value switches to that slot so the screen sees a real change. Existing wiim_player node and its commands are unchanged. parse_status now also returns title/artist/album. Live display of the labels not yet confirmed on the eisy.

## 2026-12-04T02:30:58.697925+00:00

1.1.1: live test of 1.1.0 showed the system refused the Now Playing node (addnode HTTP 400; later sets 404) because it was created as a child of the WiiM node, which itself is not a primary node. Now Playing node is now created under the controller (same as the WiiM node, and like other published plugins). clean_text also unescapes HTML entities (&amp; -> &). New tests for both.

Sources consulted: udi_python_interface/API.md at master · UniversalDevicesInc/udi_python_interface · GitHub (MIT), udi-presenceUnifi-nodeserver/unifi_poly.py at main · UniversalDevicesInc-PG3/udi-presenceUnifi-nodeserver · GitHub (GPL-3.0), GitHub - UniversalDevicesInc/polyglot-v3-nodejs-interface: Node.js module for NodeServers using Polyglot-v3 (MIT), udi-somfy-poly/somfy-urts-poly.py at master · PG3Plugins/udi-somfy-poly · GitHub, Package - pgc_interface, Making node.primary and node.parent consistent · Issue #6 · UniversalDevicesInc/pg3-python-interface · GitHub (MIT), Node server Tutorial - Universal Devices, Inc. Wiki, GitHub - UniversalDevicesInc/pgc-nodejs-interface: Node.js module for NodeServers using Polyglot cloud (PGC) · GitHub (MIT), GitHub - UniversalDevicesInc/polyglot-v2-nodejs-interface: Node.js module for NodeServers using Polyglot-v2 · GitHub (MIT)

## 2026-12-04T02:38:42.174516+00:00

1.1.2: live test of 1.1.1 showed the Now Playing node now appears and shows title/artist, but (1) '&' in a song/artist showed as '&amp;amp;' on screen -> label text now goes through label_safe ('&' -> 'and', '<' '>' -> parentheses); (2) Playback showed Stopped while playing, because the first ST update was sent before the system had saved the new node (UI log: 'No record was found for an update') and was then skipped as 'no change' -> the Now Playing node now forces ST for its first 3 status reads. Tests updated (+3).

