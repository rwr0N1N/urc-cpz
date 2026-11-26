# URC for CardputerZero

**URC (Universal Relay Chat)** client for the M5Stack **CardputerZero**: chat rooms,
private messages, unread counters, sound and LED alerts, in a 320x170 UI made for the
46-key keyboard. It talks to the same relay server as the URC clients for the
Cardputer, Cardputer ADV, PicoCalc and T-Deck.

## Features
- Rooms screen with member counts and unread badges per room
- Private messages (`/msg nick text`), reply with `/r` or Ctrl+R
- Settings menu: notification sound, backlight dimming, message LED, timestamps, language (English / Português), profile, nick
- Battery indicator, connection state, auto-reconnect
- No Fn needed to navigate menus (you can teach the app your own arrow keys)

## Install
From the CardputerZero Store (search for **URC Chat**), or build it yourself:

```bash
git clone https://github.com/rwr0N1N/urc-cpz && cd urc-cpz
./build_deb.sh
sudo dpkg -i dist/urc_*_arm64.deb
```

Needs `python3`, `python3-pygame`, `python3-evdev` and `python3-requests`.

## Usage
Open **URC** from the launcher, pick a nick, pick a room. Type `/help` in a chat for the
command list, or open *Settings > Keyboard shortcuts*. Hold **ESC for 1 s** to exit.

Config and log live in `~/.config/urc/` (`config.json`, `urc.log`).
A notification sound is optional: put a `msn_notify.wav` or `ding.wav` in that folder.

## Server
The default server is the public URC relay. Change `"server"` in `config.json` to use your own
(the API is a few JSON endpoints: `/api/register`, `/api/send`, `/api/poll`, `/api/rooms`, `/api/profile`).

## Tools
- `tools/shot.py` captures the screen to `~/urc/screenshots/NAME.png` (for store screenshots)
- `tools/make_logo.py` regenerates `urc_logo.png`

## License
MIT, see `LICENSE`.
