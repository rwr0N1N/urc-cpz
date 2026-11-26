#!/usr/bin/env python3
# urc.py - cliente URC (Universal Relay Chat) para o Cardputer Zero - v2.2.1
#
#   python3 urc.py --standalone   -> para o launcher enquanto corre (testes por SSH)
#   (sem flag)                    -> lançado pelo APPLaunch
#
# Fluxo igual ao do ZeroCalc: nick -> salas -> chat (ESC volta às salas) -> /me perfil.
# Extras do CPZ: bateria, backlight que baixa em repouso, mensagens não lidas por
# sala, aviso de PM, Ctrl+R / "/r" para responder, LED.
# Config e log: na pasta do script se for gravável, senão em ~/.config/urc
# (ou na pasta indicada em URC_HOME). ESC premido 1 s = sair.
import glob
import json
import math
import mmap
import os
import queue
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import traceback
import uuid
import wave

import pygame
import requests
from evdev import InputDevice, ecodes

VERSION = "2.4.0"
CFG_VER = 2
W, H = 320, 170
FB = "/dev/fb0"
KBD = "/dev/input/cardputer-zero-internal"
SVC = "APPLaunch.service"
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
LINE_H = 14
BACKLIGHT_GLOB = "/sys/class/backlight/*"
LED_PATH = "/sys/class/leds/ACT"


def pick_conf_dir():
    env = os.environ.get("URC_HOME")
    here = os.path.dirname(os.path.abspath(__file__))
    if env:
        p = env
    elif os.path.exists(os.path.join(here, "config.json")) or os.access(here, os.W_OK):
        p = here
    else:
        p = os.path.expanduser("~/.config/urc")
    try:
        os.makedirs(p, exist_ok=True)
    except OSError:
        pass
    return p


APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONF_DIR = pick_conf_dir()
CFG_PATH = os.path.join(CONF_DIR, "config.json")
LOG_PATH = os.path.join(CONF_DIR, "urc.log")

DEFAULT_SERVER = "https://rwr0n1n.pythonanywhere.com"
ROOMS = ["General", "Hardware", "Anarchy"]
SERVER_CMDS = ("/msg", "/profile", "/perfil", "/kick", "/unban", "/unkick")
MAX_MSG = 240
MAX_ENTRIES = 250

# leitores de áudio tentados por ordem (o mesmo som do ZeroCalc: msn_notify.wav)
PLAYERS = [
    ("pw-play", ["pw-play"]),
    ("paplay", ["paplay"]),
    ("aplay", ["aplay", "-q"]),
    ("aplay hw:0,0", ["aplay", "-D", "hw:0,0", "-q"]),
]

BG = (10, 12, 20)
BAR = (0, 70, 140)
WHITE = (230, 230, 230)
GREEN = (120, 255, 120)
CYAN = (0, 207, 255)
GREY = (140, 140, 150)
DIM = (100, 105, 120)
YELLOW = (255, 220, 0)
AMBER = (255, 183, 0)
MAGENTA = (210, 120, 255)
RED = (255, 80, 90)
SEL_BG = (60, 50, 0)
NICK_COLORS = [(0, 207, 255), (255, 160, 90), (190, 130, 255),
               (120, 230, 170), (255, 120, 160), (230, 210, 100)]

# Mapa gravado com cpz_keymap.py (camada SYM = tecla CD, código 383)
SYM_MAP = {
    27: "@", 39: "#", 40: "$", 41: "%", 43: "^", 51: "&", 52: "*", 53: "(", 94: ")",
    71: "-", 70: "_", 73: "=", 72: "+", 74: "[", 75: "]", 76: "{", 77: "}",
    86: "\\", 89: "|", 79: ";", 80: ":", 81: "'", 82: '"', 90: ",", 91: ".",
    83: "<", 85: ">", 92: "/", 93: "?", 69: "`", 55: "~",
}
FN_ARROWS = {103: "UP", 108: "DOWN", 105: "LEFT", 106: "RIGHT"}
MOD_GROUPS = {42: "shift", 54: "shift", 389: "fn", 383: "sym",
              29: "ctrl", 97: "ctrl", 56: "alt", 100: "alt"}
LETTERS = {ecodes.ecodes["KEY_" + c]: c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
DIGITS = dict(zip(range(2, 12), "1234567890"))
SHIFT_DIGITS = dict(zip("1234567890", "!@#$%^&*()"))

LANG = "en"

# Interface texts: key -> (English, Português). English is the default language.
STR = {
    "help_me": ("/me  your profile (age,country,bio)", "/me  o teu perfil (idade,pais,bio)"),
    "help_msg": ("/msg nick text  private message", "/msg nick texto  mensagem privada"),
    "help_r": ("/r [text]  reply to last PM (Ctrl+R)", "/r [texto]  responde ao último PM (Ctrl+R)"),
    "help_profile": ("/profile nick  view profile", "/profile nick  ver perfil"),
    "help_nick": ("/nick new  change nick", "/nick novo  muda de nick"),
    "help_room": ("/room name  or Tab: change room", "/room nome  ou Tab: muda de sala"),
    "help_rooms": ("/rooms  who is in each room", "/rooms  quem está em cada sala"),
    "help_sound": ("/sound on|off|test|use N", "/sound on|off|test|use N"),
    "help_dim": ("/dim off|N|level N   /led on|off|test", "/dim off|N|level N   /led on|off|test"),
    "help_misc": ("/bat  /time  /clear  /lang  /settings  /quit", "/bat  /time  /clear  /lang  /settings  /quit"),
    "help_esc": ("ESC: rooms  |  Fn+arrows: cursor/scroll", "ESC: salas  |  Fn+setas: cursor/rolar"),
    "help_esc_hold": ("Hold ESC 1 s: exit", "ESC premido 1 s: sair"),
    "snd_none": ("No audio player or no sound file.", "Sem leitor de áudio ou sem ficheiro de som."),
    "snd_test": ("Sound test: note which one you hear, then /sound use N",
                 "Teste de som: vê qual se ouve e usa /sound use N"),
    "snd_playing": ("playing %d: %s", "a tocar %d: %s"),
    "snd_end": ("Test finished. /sound use 0 = automatic", "Fim do teste. /sound use 0 = automático"),
    "bl_perm": ("Backlight: no permission, /dim disabled (see urc.log).",
                "Backlight sem permissão: /dim desligado (ver urc.log)."),
    "bl_none": ("no backlight", "sem backlight"),
    "bl_noperm": ("no permission for the backlight", "sem permissão para o backlight"),
    "off": ("off", "desligado"),
    "on": ("on", "ligado"),
    "bl_desc": ("dims to %d%% after %d s", "baixa para %d%% ao fim de %d s"),
    "led_na": ("ACT LED unavailable (see urc.log).", "LED ACT indisponível (ver urc.log)."),
    "led_blinked": ("LED: blinked %d times.", "LED: piscou %d vezes."),
    "led_perm": ("LED: no permission, disabled (see urc.log).", "LED sem permissão: desligado (ver urc.log)."),
    "banned_dev": ("This device is banned from the server.", "Este dispositivo está banido do servidor."),
    "reg_err": ("Registration error %d, retrying...", "Erro %d no registo, nova tentativa..."),
    "send_fail": ("Send failed (no network). Try again.", "Falhou o envio (sem rede). Tenta outra vez."),
    "refused": ("Server refused: %s", "Servidor recusou: %s"),
    "refused_default": ("refused", "recusado"),
    "send_err": ("Send error %d.", "Erro %d no envio."),
    "rooms_fail": ("Could not get the rooms.", "Não consegui obter as salas."),
    "prof_ok": ("Profile updated.", "Perfil atualizado."),
    "prof_err": ("Profile error %d.", "Erro %d no perfil."),
    "prof_fail": ("Profile update failed (no network).", "Falhou o perfil (sem rede)."),
    "connected": ("Connected as %s", "Ligado como %s"),
    "nick_taken": ("The nick '%s' is already in use. Pick another.",
                   "O nick '%s' já está em uso. Escolhe outro."),
    "rooms_lbl": ("Rooms: ", "Salas: "),
    "joining": ("Joining #%s...", "A entrar em #%s..."),
    "nick_bad": ("Invalid nick: 1 to 8 letters, numbers, _ or -",
                 "Nick inválido: 1 a 8 letras, números, _ ou -"),
    "registering": ("Registering as %s...", "A registar como %s..."),
    "prof_fmt_err": ("Error! Use commas: age,country,bio", "Erro! Usa as vírgulas: idade,pais,bio"),
    "saved": ("Saved!", "Guardado com sucesso!"),
    "no_pm": ("Nobody has sent you a PM yet.", "Ainda ninguém te mandou PM."),
    "snd_auto": ("Sound player: automatic.", "Leitor de som: automático."),
    "snd_player": ("Sound player: %s", "Leitor de som: %s"),
    "snd_badidx": ("Invalid player (0 to %d).", "Leitor inválido (0 a %d)."),
    "snd_on": ("Sound on.", "Som ligado."),
    "snd_on_noplayer": ("Sound on, but no audio player found.", "Som ligado, mas nao ha leitor de áudio."),
    "snd_off": ("Sound off.", "Som desligado."),
    "bl_lbl": ("Backlight: ", "Backlight: "),
    "dim_usage": ("Usage: /dim off | /dim 90 (seconds) | /dim level 15 (%)",
                  "Uso: /dim off | /dim 90 (segundos) | /dim level 15 (%)"),
    "led_state": ("LED %s.", "LED %s."),
    "nick_usage": ("Usage: /nick newnick", "Uso: /nick novonick"),
    "bat": ("Battery: %d%%%s", "Bateria: %d%%%s"),
    "charging": (" (charging)", " (a carregar)"),
    "bat_none": ("No battery reading.", "Sem leitura de bateria."),
    "set_usage": ("Usage: /set age 30 | /set country PT | /set bio text",
                  "Uso: /set age 30 | /set country PT | /set bio texto"),
    "unknown_cmd": ("Unknown command: %s (/help)", "Comando desconhecido: %s (/help)"),
    "lang_set": ("Language: English", "Idioma: Português"),
    "lang_usage": ("Usage: /lang en | /lang pt", "Uso: /lang en | /lang pt"),
    "st_connecting": ("CONNECTING", "A LIGAR"),
    "st_offline": ("OFFLINE", "OFFLINE"),
    "st_banned": ("BANNED", "BANIDO"),
    "new_n": ("+%d new", "+%d novas"),
    "nick_title": ("URC  pick a nick", "URC  escolhe um nick"),
    "pm_new": ("New PM from %s (%d)", "PM novo de %s (%d)"),
    "prof_title": ("MY PROFILE (age,country,bio)", "MEU PERFIL (idade,pais,bio)"),
    "prof_format": ("Format: age,country,bio", "Formato: idade,pais,bio"),
    "prof_example": ("Ex: 30,Portugal,Maker fan", "Ex: 30,Portugal,Maker fanatico"),
    "prof_current": ("Current:", "Atual:"),
    "prof_hint": ("[Enter] save   [ESC] back to chat", "[Enter] guardar   [ESC] voltar ao chat"),
    "set_title": ("SETTINGS", "DEFINIÇÕES"),
    "set_sound": ("Notification sound", "Som de notificação"),
    "set_player": ("Sound player", "Leitor de som"),
    "set_test_snd": ("Test sound", "Testar som"),
    "set_dim": ("Screen dimming", "Escurecer ecrã"),
    "set_dim_lvl": ("Dim level", "Nível de brilho"),
    "set_led": ("Message LED", "LED de mensagem"),
    "set_test_led": ("Test LED", "Testar LED"),
    "set_time": ("Show timestamps", "Mostrar horas"),
    "set_lang": ("Language", "Idioma"),
    "set_profile": ("My profile", "O meu perfil"),
    "set_nick": ("Change nick", "Mudar de nick"),
    "set_navkeys": ("Arrow keys (no Fn)", "Setas (sem Fn)"),
    "set_shortcuts": ("Keyboard shortcuts", "Atalhos do teclado"),
    "set_commands": ("Chat commands", "Comandos do chat"),
    "set_about": ("About", "Sobre"),
    "v_auto": ("auto", "auto"),
    "v_default": ("default", "predefinido"),
    "v_learned": ("learned", "aprendidas"),
    "set_hint": ("↑↓ select   ←→/Enter change   ESC back", "↑↓ escolher   ←→/Enter mudar   ESC volta"),
    "info_hint": ("↑↓ scroll   ESC back", "↑↓ rolar   ESC volta"),
    "settings_row": ("Settings", "Definições"),
    "rooms_hint1": ("↑↓ choose   Enter open", "↑↓ escolher   Enter abrir"),
    "rooms_hint2": ("1-3 room   S settings   Hold ESC 1s: exit", "1-3 sala   S definições   ESC 1s: sair"),
    "learn_title": ("ARROW KEYS WITHOUT Fn", "SETAS SEM Fn"),
    "learn_press": ("Press the key you want for %s", "Carrega na tecla que queres para %s"),
    "learn_dir_UP": ("UP", "CIMA"), "learn_dir_DOWN": ("DOWN", "BAIXO"),
    "learn_dir_LEFT": ("LEFT", "ESQUERDA"), "learn_dir_RIGHT": ("RIGHT", "DIREITA"),
    "learn_hint": ("(no Fn, no Sym)   ESC cancel", "(sem Fn nem Sym)   ESC cancela"),
    "learn_dup": ("That key is already used, try another.", "Essa tecla já foi usada, tenta outra."),
    "learn_done": ("Arrow keys saved.", "Setas guardadas."),
    "learn_reset": ("Arrow keys: back to default.", "Setas: voltou ao predefinido."),
    "sc_1": ("Menus: arrows, or ; . , / (Sym)", "Menus: setas, ou ; . , / (Sym)"),
    "sc_2": ("Fn+arrows: cursor / scroll in chat", "Fn+setas: cursor / rolar no chat"),
    "sc_3": ("Tab, Shift+Tab: next / prev room", "Tab, Shift+Tab: sala seguinte / anterior"),
    "sc_4": ("Ctrl+P, Ctrl+N: message history", "Ctrl+P, Ctrl+N: histórico"),
    "sc_5": ("Ctrl+A, Ctrl+E: line start / end", "Ctrl+A, Ctrl+E: início / fim da linha"),
    "sc_6": ("Ctrl+U: clear the line", "Ctrl+U: apagar a linha"),
    "sc_7": ("Ctrl+R: reply to last PM", "Ctrl+R: responder ao último PM"),
    "sc_8": ("Shift+Backspace: delete forward", "Shift+Backspace: apagar à frente"),
    "sc_9": ("Double-tap Fn / Sym / Shift: latch it", "Toque duplo em Fn / Sym / Shift: fixa"),
    "sc_10": ("ESC: clear line / go back", "ESC: limpar linha / voltar"),
    "sc_11": ("Hold ESC 1 s: exit URC", "ESC premido 1 s: sair do URC"),
    "about_server": ("Server: %s", "Servidor: %s"),
    "about_cfg": ("Config: %s", "Config: %s"),
    "about_log": ("Log: %s", "Log: %s"),
    "welcome": ("Welcome! Pick a nick (max 8: letters, numbers, _ or -) and press Enter.",
                "Bem-vindo! Escolhe um nick (máx. 8: letras, números, _ ou -) e carrega Enter."),
}

MENU_MODES = ("rooms", "settings", "info", "learn")
NAV_CHARS = {";": "UP", ".": "DOWN", ",": "LEFT", "/": "RIGHT"}
NAV_DIRS = ("UP", "DOWN", "LEFT", "RIGHT")
SET_ITEMS = ["sound", "player", "test_snd", "dim", "dim_lvl", "led", "test_led", "time",
             "lang", "profile", "nick", "navkeys", "shortcuts", "commands", "about"]
DIM_STEPS = [0, 30, 60, 120, 300]

HELP_KEYS = ["help_me", "help_msg", "help_r", "help_profile", "help_nick", "help_room",
             "help_rooms", "help_sound", "help_dim", "help_misc", "help_esc", "help_esc_hold"]


def set_lang(code):
    global LANG
    LANG = "pt" if str(code).lower().startswith("pt") else "en"


def tr(key, *args):
    """Texto da interface no idioma ativo (en por defeito)."""
    en, pt = STR[key]
    text = pt if LANG == "pt" else en
    return text % args if args else text


DEFAULTS = {
    "server": DEFAULT_SERVER, "nick": "", "hw_id": "", "room": "General",
    "poll_secs": 2, "sound": True, "sound_player": 0, "show_time": True,
    "dim_secs": 60, "dim_level": 10, "led": True, "lang": "en",
    "age": "??", "country": "??", "bio": "No bio.", "cfg_ver": CFG_VER,
}


# ------------------------------------------------------------------ utilitários
def systemctl(action):
    subprocess.run(["systemctl", "--user", action, SVC],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def log_line(text):
    try:
        with open(LOG_PATH, "a") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), text))
    except Exception:
        pass


def make_hw_id():
    for iface in ("wlan0", "eth0"):
        try:
            mac = open("/sys/class/net/%s/address" % iface).read().strip()
            mac = mac.replace(":", "").upper()
            if mac and mac != "000000000000":
                return "CPZ-" + mac
        except Exception:
            pass
    return "CPZ-" + uuid.uuid4().hex[:12].upper()


def save_config(cfg):
    tmp = CFG_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=1, ensure_ascii=False)
    os.replace(tmp, CFG_PATH)


def load_config():
    cfg = dict(DEFAULTS)
    loaded = {}
    try:
        with open(CFG_PATH) as f:
            loaded = json.load(f)
        cfg.update(loaded)
    except Exception:
        pass
    if loaded.get("cfg_ver", 1) < CFG_VER:
        cfg["poll_secs"] = DEFAULTS["poll_secs"]
        cfg["cfg_ver"] = CFG_VER
    set_lang(cfg.get("lang", "en"))
    if not cfg.get("hw_id"):
        cfg["hw_id"] = make_hw_id()
    if cfg.get("room") not in ROOMS:
        cfg["room"] = "General"
    save_config(cfg)
    return cfg


def safe_text(s):
    out = []
    for ch in str(s):
        o = ord(ch)
        if ch in "\r\n\t":
            out.append(" ")
        elif o < 32 or 0x7F <= o < 0xA0:
            continue
        elif o > 0xFFFF:
            out.append("?")
        else:
            out.append(ch)
    return "".join(out)


def valid_nick(n):
    return (1 <= len(n) <= 8 and n.isascii()
            and all(c.isalnum() or c in "_-" for c in n))


def nick_color(user):
    return NICK_COLORS[sum(map(ord, user)) % len(NICK_COLORS)]


def read_file(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except Exception:
        return default


def read_int(path, default=None):
    v = read_file(path)
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def write_sys(path, value):
    """Escreve num ficheiro do sysfs; se não houver permissão tenta sudo sem password."""
    data = str(value)
    try:
        with open(path, "w") as f:
            f.write(data)
        return True
    except PermissionError:
        pass
    except OSError as e:
        log_line("sysfs %s erro: %s" % (path, e))
        return False
    try:
        r = subprocess.run(["sudo", "-n", "tee", path], input=data.encode(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=4)
        return r.returncode == 0
    except Exception:
        return False


def wrap_runs(runs, cols, indent=2):
    chars = []
    for color, s in runs:
        for ch in s:
            chars.append((color, ch))
    lines = []
    i = 0
    first = True
    while first or i < len(chars):
        width = cols if first else max(1, cols - indent)
        seg = chars[i:i + width]
        i += width
        line = []
        if not first and indent:
            line.append([BG, " " * indent])
        for color, ch in seg:
            if line and line[-1][0] == color:
                line[-1][1] += ch
            else:
                line.append([color, ch])
        lines.append(line)
        first = False
    return lines


def build_lines(e, cols, show_time):
    kind, user, text, tm = e["kind"], e["user"], e["text"], e["time"]
    runs = []
    if kind == "sys":
        runs = [(AMBER, "* " + text)]
    elif kind == "local":
        runs = [(GREY, text)]
    else:
        if show_time and tm:
            runs.append((DIM, tm + " "))
        if kind == "pm":
            runs.append((MAGENTA, "[PM] %s: %s" % (user, text)))
        else:
            ucolor = CYAN if kind == "me" else nick_color(user)
            runs.append((ucolor, user + ": "))
            runs.append((YELLOW if e["mention"] else WHITE, text))
    return wrap_runs(runs, cols, 2)


def make_ding(path):
    rate = 22050
    frames = bytearray()
    for freq, dur in ((880, 0.07), (1320, 0.09)):
        n = int(rate * dur)
        for i in range(n):
            env = 1.0 - i / n
            v = int(12000 * env * math.sin(2 * math.pi * freq * i / rate))
            frames += struct.pack("<h", v)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


def pick_sound():
    """msn_notify.wav (o mesmo do ZeroCalc) se existir, senão um beep gerado."""
    for d in (CONF_DIR, APP_DIR):
        for name in ("msn_notify.wav", "ding.wav"):
            p = os.path.join(d, name)
            if os.path.exists(p):
                return p
    p = os.path.join(CONF_DIR, "ding.wav")
    try:
        make_ding(p)
        return p
    except Exception:
        return None


class Sound:
    """Toca o som de notificação; se um leitor falhar tenta o seguinte."""

    def __init__(self, cfg, ui_q):
        self.cfg = cfg
        self.ui_q = ui_q
        self.players = []
        for label, argv in PLAYERS:
            exe = shutil.which(argv[0])
            if exe:
                self.players.append((label, [exe] + argv[1:]))
        self.path = pick_sound()
        self.last = 0.0
        self.good = None

    def say(self, text):
        self.ui_q.put(("local", text))

    def run_one(self, i):
        label, argv = self.players[i]
        try:
            r = subprocess.run(argv + [self.path], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15)
        except Exception as e:
            log_line("som %s erro: %s" % (label, e))
            return False
        if r.returncode != 0:
            log_line("som %s rc=%d" % (label, r.returncode))
            return False
        return True

    def order(self):
        n = len(self.players)
        pref = int(self.cfg.get("sound_player", 0) or 0)
        if 1 <= pref <= n:
            return [pref - 1]
        order = list(range(n))
        if self.good is not None and self.good in order:
            order.remove(self.good)
            order.insert(0, self.good)
        return order

    def _play(self):
        for i in self.order():
            if self.run_one(i):
                self.good = i
                return

    def play(self, force=False):
        now = time.time()
        if not self.players or not self.path:
            return False
        if not force and now - self.last < 2:
            return False
        self.last = now
        threading.Thread(target=self._play, daemon=True).start()
        return True

    def test(self):
        if not self.players or not self.path:
            self.say(tr("snd_none"))
            return
        threading.Thread(target=self._test, daemon=True).start()

    def _test(self):
        self.say(tr("snd_test"))
        for i, (label, _) in enumerate(self.players):
            self.say(tr("snd_playing", i + 1, label))
            self.run_one(i)
            time.sleep(0.5)
        self.say(tr("snd_end"))


class Power:
    """Bateria (BQ27220) e backlight (baixa em repouso, acorda com tecla ou mensagem)."""

    def __init__(self, cfg, ui_q):
        self.cfg = cfg
        self.ui_q = ui_q
        self.bat = None
        for d in sorted(glob.glob("/sys/class/power_supply/*")):
            if os.path.exists(d + "/capacity"):
                typ = read_file(d + "/type", "Battery")
                if typ == "Battery":
                    self.bat = d
                    break
        self.bl = None
        for d in sorted(glob.glob(BACKLIGHT_GLOB)):
            if os.path.exists(d + "/brightness") and os.path.exists(d + "/max_brightness"):
                self.bl = d
                break
        self.max = read_int(self.bl + "/max_brightness", 0) if self.bl else 0
        self.orig = read_int(self.bl + "/brightness", self.max) if self.bl else 0
        self.dimmed = False
        self.can_write = bool(self.bl and self.max)
        self.warned = False
        self.cache_t = 0.0
        self.cache = None

    def say(self, text):
        self.ui_q.put(("local", text))

    def battery(self):
        """(percentagem, a carregar) ou None. Lê o sysfs no máximo de 10 em 10 s."""
        now = time.time()
        if now - self.cache_t < 10 and self.cache_t:
            return self.cache
        self.cache_t = now
        self.cache = None
        if self.bat:
            pct = read_int(self.bat + "/capacity")
            if pct is not None:
                st = (read_file(self.bat + "/status", "") or "").lower()
                self.cache = (max(0, min(100, pct)), st in ("charging", "full"))
        return self.cache

    def _set(self, value):
        ok = write_sys(self.bl + "/brightness", value)
        if not ok:
            self.can_write = False
            log_line("backlight: no permission to write %s/brightness" % self.bl)
            if not self.warned:
                self.warned = True
                self.say(tr("bl_perm"))
        return ok

    def dim(self):
        if not self.can_write or self.dimmed:
            return
        cur = read_int(self.bl + "/brightness", self.max)
        level = max(1, min(100, int(self.cfg.get("dim_level", 10) or 10)))
        target = max(1, int(round(self.max * level / 100.0)))
        if cur <= target:
            return
        self.orig = cur
        if self._set(target):
            self.dimmed = True

    def wake(self):
        if self.dimmed:
            self.dimmed = False
            self._set(max(1, self.orig))

    def describe(self):
        if not self.bl:
            return tr("bl_none")
        if not self.can_write:
            return tr("bl_noperm")
        ds = int(self.cfg.get("dim_secs", 60) or 0)
        lv = int(self.cfg.get("dim_level", 10) or 10)
        if ds <= 0:
            return tr("off")
        return tr("bl_desc", lv, ds)


class Led:
    """Pisca o LED ACT quando chega uma mensagem. Só mexe no brilho (o trigger fica
    como está) e repõe o valor que o LED tinha."""

    def __init__(self, ui_q):
        self.ui_q = ui_q
        self.ok = os.path.exists(LED_PATH + "/brightness")
        self.busy = False
        self.warned = False

    def say(self, text):
        self.ui_q.put(("local", text))

    def blink(self, times=3, report=False):
        if not self.ok or self.busy:
            if report and not self.ok:
                self.say(tr("led_na"))
            return
        threading.Thread(target=self._blink, args=(times, report), daemon=True).start()

    def _blink(self, times, report):
        self.busy = True
        orig = read_int(LED_PATH + "/brightness", 0) or 0
        try:
            mx = read_int(LED_PATH + "/max_brightness", 1) or 1
            first = 0 if orig > 0 else mx
            second = mx if first == 0 else 0
            for _ in range(times):
                if not write_sys(LED_PATH + "/brightness", first):
                    self.fail("no permission on LED brightness")
                    return
                time.sleep(0.15)
                write_sys(LED_PATH + "/brightness", second)
                time.sleep(0.15)
            if report:
                self.say(tr("led_blinked", times))
        finally:
            write_sys(LED_PATH + "/brightness", orig)
            self.busy = False

    def fail(self, why):
        self.ok = False
        log_line("led: %s" % why)
        if not self.warned:
            self.warned = True
            self.say(tr("led_perm"))


# ------------------------------------------------------------------ teclado
class Keyboard:
    """Converte eventos evdev do teclado do CPZ em ações."""

    def __init__(self):
        self.down = {}
        self.nav = {}          # código físico -> UP/DOWN/LEFT/RIGHT (aprendido nas definições)
        self.menu = False      # True nos menus: aí as teclas aprendidas navegam
        self.capture = False   # True durante a aprendizagem: devolve o código cru

    def set_nav(self, conf):
        self.nav = {}
        if isinstance(conf, dict):
            for d, code in conf.items():
                if d in NAV_DIRS and isinstance(code, int):
                    self.nav[code] = d

    def active(self, group):
        return group in self.down.values()

    def feed(self, ev):
        if ev.type != ecodes.EV_KEY:
            return None
        c, v = ev.code, ev.value
        if c in MOD_GROUPS:
            if v == 0:
                self.down.pop(c, None)
            elif v == 1:
                self.down[c] = MOD_GROUPS[c]
            return None
        if c == ecodes.KEY_ESC:
            if v == 1:
                return ("esc_down",)
            if v == 0:
                return ("esc_up",)
            return None
        if v == 0:
            return None
        if self.capture:
            return ("raw", c) if v == 1 else None
        if self.menu and c in self.nav:
            return ("key", self.nav[c])
        shift = self.active("shift")
        ctrl = self.active("ctrl")
        if c in FN_ARROWS:
            return ("key", FN_ARROWS[c])
        if c in SYM_MAP:
            return ("char", SYM_MAP[c])
        if ctrl and c in LETTERS:
            return ("ctrl", LETTERS[c])
        if c in LETTERS:
            ch = LETTERS[c]
            return ("char", ch.upper() if shift else ch.lower())
        if c in DIGITS:
            d = DIGITS[c]
            return ("char", SHIFT_DIGITS[d] if shift else d)
        if c == ecodes.KEY_SPACE:
            return ("char", " ")
        if c == ecodes.KEY_ENTER:
            return ("key", "ENTER")
        if c == ecodes.KEY_BACKSPACE:
            return ("key", "DELETE" if shift else "BACKSPACE")
        if c == ecodes.KEY_TAB:
            return ("key", "BACKTAB" if shift else "TAB")
        return None


# ------------------------------------------------------------------ ecrã
class Screen:
    """Desenha em memória (pygame) e copia para o /dev/fb0 por mmap."""

    def __init__(self):
        pygame.font.init()
        self.surf = pygame.Surface((W, H), 0, 16, (0xF800, 0x07E0, 0x001F, 0))
        try:
            self.font = pygame.font.Font(FONT_PATH, 12)
            self.font_big = pygame.font.Font(FONT_PATH, 16)
        except Exception:
            self.font = pygame.font.Font(None, 16)
            self.font_big = pygame.font.Font(None, 22)
        self.cw = max(1, self.font.size("M")[0])
        self.cwb = max(1, self.font_big.size("M")[0])
        try:
            self.stride = int(open("/sys/class/graphics/fb0/stride").read())
        except Exception:
            self.stride = W * 2
        self.size = self.stride * H
        self.pitch = self.surf.get_pitch()
        self.fd = os.open(FB, os.O_RDWR)
        self.mm = mmap.mmap(self.fd, self.size, mmap.MAP_SHARED,
                            mmap.PROT_READ | mmap.PROT_WRITE)

    def present(self):
        raw = self.surf.get_buffer().raw
        if self.pitch == self.stride:
            self.mm[0:self.size] = raw[:self.size]
        else:
            for y in range(H):
                a = y * self.stride
                b = y * self.pitch
                self.mm[a:a + W * 2] = raw[b:b + W * 2]

    def close(self):
        try:
            self.mm.close()
            os.close(self.fd)
        except Exception:
            pass


# ------------------------------------------------------------------ rede
class Net(threading.Thread):
    """Fala com o servidor URC (API JSON) numa thread própria."""

    def __init__(self, cfg, ui_q):
        super().__init__(daemon=True)
        self.cfg = cfg
        self.ui_q = ui_q
        self.out = queue.Queue()
        self.cmds = queue.Queue()
        self.lock = threading.Lock()
        self.room = cfg["room"]
        self.nick = cfg["nick"]
        self.hw = cfg["hw_id"]
        self.gen = 0
        self.last_id = 0
        self.synced_gen = -1
        self.registered = False
        self.idle = False
        self.chat_active = False
        self.fast_rooms = False
        self.state = "connecting"
        self.fails = 0
        self.retry_at = 0.0
        self.next_poll = 0.0
        self.next_rooms = 0.0
        self.next_unread = 0.0
        self.base = {}          # sala -> maior id já visto (None = ainda não medido)
        self.pm_base = None     # maior id de PM já visto
        self.stop_flag = threading.Event()
        self.wake = threading.Event()
        self.sess = requests.Session()
        self.sess.headers["User-Agent"] = "URC-CPZ/" + VERSION

    # --- chamadas vindas do UI
    def set_view(self, chat_active, fast_rooms):
        """Só se faz polling das mensagens quando estás no chat (como no ZeroCalc)."""
        self.chat_active = chat_active
        self.fast_rooms = fast_rooms
        if fast_rooms:
            self.next_rooms = 0.0
            self.next_unread = 0.0
        if chat_active:
            self.next_poll = 0.0
        self.wake.set()

    def change_room(self, room):
        with self.lock:
            if self.last_id > 0:
                self.base[self.room] = max(self.base.get(self.room) or 0, self.last_id)
            self.room = room
            self.gen += 1
            self.last_id = 0
            self.next_poll = 0.0
            gen = self.gen
        self.wake.set()
        return gen

    def set_nick(self, nick):
        with self.lock:
            self.nick = nick
            self.registered = False
            self.retry_at = 0.0
        self.wake.set()

    def send(self, text):
        self.out.put(text)
        self.wake.set()

    def request_rooms(self):
        self.cmds.put(("rooms",))
        self.wake.set()

    def push_profile(self):
        self.cmds.put(("profile",))
        self.wake.set()

    def stop(self):
        self.stop_flag.set()
        self.wake.set()

    # --- internos
    def url(self, path):
        return self.cfg["server"].rstrip("/") + path

    def emit(self, *a):
        self.ui_q.put(a)

    def set_state(self, st):
        if st != self.state:
            self.state = st
            self.emit("state", st)

    def fail(self):
        self.fails += 1
        if self.fails >= 2:
            self.set_state("offline")

    @staticmethod
    def json(r):
        try:
            d = r.json()
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    def run(self):
        while not self.stop_flag.is_set():
            try:
                self.step()
            except Exception as e:
                log_line("net erro: %s" % traceback.format_exc())
                self.emit("sys", "erro interno: %s" % str(e)[:40])
                time.sleep(2)
            self.wake.wait(0.25)
            self.wake.clear()

    def step(self):
        if not self.nick:
            return
        if not self.registered:
            self.do_register()
            return
        try:
            while True:
                c = self.cmds.get_nowait()
                if c[0] == "rooms":
                    self.do_rooms(show=True)
                elif c[0] == "profile":
                    self.do_profile()
        except queue.Empty:
            pass
        try:
            while True:
                self.do_send(self.out.get_nowait())
        except queue.Empty:
            pass
        now = time.time()
        if self.chat_active and now >= self.next_poll:
            self.do_poll()
        if now >= self.next_rooms:
            self.do_rooms()
        if now >= self.next_unread:
            self.do_unread()

    def do_register(self):
        now = time.time()
        if now < self.retry_at:
            return
        with self.lock:
            nick = self.nick
        self.set_state("connecting")
        try:
            r = self.sess.post(self.url("/api/register"), json={
                "hw_id": self.hw, "nickname": nick, "mcu": "CardputerZero"},
                timeout=(6, 12))
        except requests.RequestException:
            self.fail()
            self.retry_at = time.time() + 5
            return
        data = self.json(r)
        if r.status_code == 200 and data.get("status") == "ok":
            self.registered = True
            self.fails = 0
            self.set_state("online")
            self.emit("info", data.get("stars", 1), data.get("rep_pts", 0))
            self.emit("registered", nick)
            self.next_poll = 0.0
            self.next_rooms = 0.0
            self.next_unread = 0.0
        elif r.status_code == 403:
            self.set_state("banned")
            self.emit("sys", tr("banned_dev"))
            self.retry_at = time.time() + 60
        elif r.status_code == 400 and data.get("message") == "Nick in use":
            with self.lock:
                self.nick = ""
            self.emit("nick_taken", nick)
        else:
            self.emit("sys", tr("reg_err", r.status_code))
            self.retry_at = time.time() + 10

    def do_send(self, text):
        with self.lock:
            room, nick = self.room, self.nick
        try:
            r = self.sess.post(self.url("/api/send"), json={
                "hw_id": self.hw, "user": nick, "room": room, "msg": text},
                timeout=(6, 12))
        except requests.RequestException:
            self.fail()
            self.emit("sys", tr("send_fail"))
            return
        data = self.json(r)
        if r.status_code == 200 and data.get("status") == "ok":
            self.emit("info", data.get("stars", 1), data.get("rep", 0))
            self.next_poll = 0.0
        elif r.status_code == 403:
            why = data.get("msg") or data.get("message") or tr("refused_default")
            self.emit("sys", tr("refused", why))
            if why == "BANNED":
                self.set_state("banned")
        else:
            self.emit("sys", tr("send_err", r.status_code))

    def do_poll(self):
        with self.lock:
            room, last_id, gen, nick = self.room, self.last_id, self.gen, self.nick
        try:
            r = self.sess.get(self.url("/api/poll"), params={
                "room": room, "nick": nick, "hw_id": self.hw, "last_id": last_id},
                timeout=(6, 12))
        except requests.RequestException:
            self.fail()
            self.next_poll = time.time() + min(30, 4 * max(1, self.fails))
            return
        data = self.json(r)
        now = time.time()
        if r.status_code == 403:
            self.set_state("banned")
            self.next_poll = now + 30
            return
        if r.status_code != 200 or not isinstance(data.get("messages"), list):
            self.fail()
            self.next_poll = now + min(30, 4 * max(1, self.fails))
            return
        self.fails = 0
        self.set_state("online")
        msgs = data["messages"]
        ids = []
        pm_ids = []
        for m in msgs:
            try:
                mid = int(m.get("id", 0))
            except (TypeError, ValueError):
                continue
            ids.append(mid)
            if str(m.get("msg_type", "0")) == "2":
                pm_ids.append(mid)
        with self.lock:
            valid = (gen == self.gen)
            if valid and ids:
                self.last_id = max(self.last_id, max(ids))
                self.base[room] = max(self.base.get(room) or 0, self.last_id)
            if valid and pm_ids:
                self.pm_base = max(self.pm_base or 0, max(pm_ids))
        if valid:
            if msgs:
                self.emit("msgs", gen, msgs)
            if self.synced_gen != gen:
                self.synced_gen = gen
                self.emit("synced", gen)
        base = float(self.cfg.get("poll_secs", 2))
        self.next_poll = now + base * (3 if self.idle else 1)

    def do_unread(self):
        """Conta mensagens novas nas outras salas (e PMs) sem aparecer online nelas:
        sem hw_id o servidor não mexe na presença nem escreve 'entered #sala'."""
        now = time.time()
        with self.lock:
            cur, nick = self.room, self.nick
        rooms = [r for r in ROOMS if not (self.chat_active and r == cur)]
        for room in rooms:
            with self.lock:
                base = self.base.get(room)
            try:
                r = self.sess.get(self.url("/api/poll"), params={
                    "room": room, "nick": nick, "last_id": base or 0, "peek": 1},
                    timeout=(6, 10))
            except requests.RequestException:
                break
            data = self.json(r)
            msgs = data.get("messages")
            if r.status_code != 200 or not isinstance(msgs, list):
                continue
            maxid = base or 0
            pub = 0
            pms = []
            for m in msgs:
                try:
                    mid = int(m.get("id", 0))
                except (TypeError, ValueError):
                    continue
                maxid = max(maxid, mid)
                mt = str(m.get("msg_type", "0"))
                user = str(m.get("user", ""))
                if mt == "2":
                    if not user.startswith("To "):
                        pms.append((mid, user))
                elif mt == "0" and user != nick:
                    pub += 1
            with self.lock:
                self.base[room] = maxid
                if self.pm_base is None:
                    self.pm_base = max([p[0] for p in pms] or [0])
                    pms = []
                else:
                    fresh = [p for p in pms if p[0] > self.pm_base]
                    if fresh:
                        self.pm_base = max(p[0] for p in fresh)
                    pms = fresh
            if base is not None and pub:
                self.emit("unread", room, pub)
            if pms:
                self.emit("pmnew", pms[-1][1], len(pms))
        gap = 4.0 if self.fast_rooms else 15.0
        self.next_unread = now + gap * (3 if self.idle else 1)

    def do_rooms(self, show=False):
        try:
            r = self.sess.get(self.url("/api/rooms"), timeout=(6, 10))
            data = self.json(r)
            if r.status_code == 200 and data:
                self.emit("rooms", data, show)
        except requests.RequestException:
            if show:
                self.emit("sys", tr("rooms_fail"))
        self.next_rooms = time.time() + (2.5 if self.fast_rooms else 30)

    def do_profile(self):
        try:
            r = self.sess.post(self.url("/api/profile"), json={
                "hw_id": self.hw, "age": self.cfg.get("age", "??"),
                "country": self.cfg.get("country", "??"),
                "bio": self.cfg.get("bio", "No bio.")}, timeout=(6, 12))
            if r.status_code == 200:
                self.emit("local", tr("prof_ok"))
            else:
                self.emit("sys", tr("prof_err", r.status_code))
        except requests.RequestException:
            self.emit("sys", tr("prof_fail"))


# ------------------------------------------------------------------ aplicação
class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.scr = Screen()
        self.dev = InputDevice(KBD)
        try:
            self.dev.grab()
        except Exception:
            pass
        self.kb = Keyboard()
        self.kb.set_nav(cfg.get("nav"))
        self.cols = max(10, (W - 8) // self.scr.cw)
        self.rows = (H - 19 - 20) // LINE_H
        self.room = cfg["room"]
        self.room_idx = ROOMS.index(self.room)
        self.nick = cfg["nick"]
        self.show_time = bool(cfg.get("show_time", True))
        self.sound_on = bool(cfg.get("sound", True))
        self.led_on = bool(cfg.get("led", True))
        self.entries = []
        self.buf = ""
        self.cur = 0
        self.hist = []
        self.hist_i = 0
        self.scroll = 0
        self.unread = {}
        self.pm_unread = 0
        self.last_pm = ""
        self.scroll_unread = 0
        self.status = ""
        self.mode = "nick"
        self.state = "connecting"
        self.stars = None
        self.rep = 0
        self.counts = {}
        self.gen = 0
        self.first_batch = True
        self.running = True
        self.sel = self.room_idx      # cursor do ecrã de salas (a última linha são as definições)
        self.set_idx = 0              # cursor das definições
        self.toast = ("", 0.0)
        self.info_lines = []
        self.info_title = ""
        self.info_scroll = 0
        self.learn = {}
        self.profile_from = "chat"
        self.esc_t = None
        self.blink = True
        self.last_blink = time.time()
        self.last_key = time.time()
        self.last_active = time.time()
        self.dirty = True
        self.ui_q = queue.Queue()
        self.net = Net(cfg, self.ui_q)
        self.sound = Sound(cfg, self.ui_q)
        self.power = Power(cfg, self.ui_q)
        self.led = Led(self.ui_q)
        self.set_mode("rooms" if self.nick else "nick")

    # --- modos de ecrã: nick | rooms | chat | profile
    def set_mode(self, mode):
        self.mode = mode
        if mode == "chat":
            self.pm_unread = 0
        self.kb.menu = mode in MENU_MODES
        self.kb.capture = (mode == "learn")
        self.net.set_view(mode == "chat", mode == "rooms")
        self.dirty = True

    def wake_screen(self):
        self.last_active = time.time()
        self.power.wake()

    def notify(self):
        """Mensagem nova que merece aviso: acorda o ecrã, som e LED."""
        self.wake_screen()
        if self.sound_on:
            self.sound.play()
        if self.led_on:
            self.led.blink()

    # --- entradas do log
    def add_entry(self, kind, user, text, tm="", mention=False):
        e = {"kind": kind, "user": user, "text": text, "time": tm,
             "mention": mention}
        e["lines"] = build_lines(e, self.cols, self.show_time)
        self.entries.append(e)
        if len(self.entries) > MAX_ENTRIES:
            del self.entries[:len(self.entries) - MAX_ENTRIES]
        return len(e["lines"])

    def rebuild_lines(self):
        for e in self.entries:
            e["lines"] = build_lines(e, self.cols, self.show_time)

    def local(self, text):
        self.add_entry("local", "", text)
        if self.mode in ("settings", "learn", "info"):
            self.toast = (text, time.time() + 4)

    # --- eventos da rede
    def pump(self):
        changed = False
        try:
            while True:
                self.handle_event(self.ui_q.get_nowait())
                changed = True
        except queue.Empty:
            pass
        return changed

    def handle_event(self, ev):
        k = ev[0]
        if k == "state":
            self.state = ev[1]
        elif k == "info":
            self.stars = ev[1]
            try:
                self.rep = int(float(ev[2] or 0))
            except (TypeError, ValueError):
                self.rep = 0
        elif k == "sys":
            self.add_entry("sys", "", safe_text(ev[1]))
        elif k == "local":
            self.local(ev[1])
        elif k == "registered":
            self.nick = ev[1]
            self.cfg["nick"] = ev[1]
            save_config(self.cfg)
            self.local(tr("connected", ev[1]))
        elif k == "nick_taken":
            self.add_entry("sys", "", tr("nick_taken", ev[1]))
            self.buf = ""
            self.cur = 0
            self.set_mode("nick")
        elif k == "rooms":
            self.counts = ev[1]
            if ev[2]:
                self.local(tr("rooms_lbl") + "  ".join(
                    "%s(%s)" % (r, self.counts.get(r, 0)) for r in ROOMS))
        elif k == "unread":
            room, n = ev[1], ev[2]
            if not (self.mode == "chat" and room == self.room):
                self.unread[room] = self.unread.get(room, 0) + n
                self.notify()
        elif k == "pmnew":
            self.last_pm = ev[1]
            self.pm_unread += ev[2]
            self.notify()
        elif k == "synced":
            if ev[1] == self.gen:
                self.first_batch = False
        elif k == "msgs":
            if ev[1] == self.gen:
                self.ingest(ev[2])

    def ingest(self, msgs):
        new_lines = 0
        new_msgs = 0
        notify = False
        for m in msgs:
            user = safe_text(m.get("user", "?"))
            text = safe_text(m.get("msg", ""))
            tm = safe_text(m.get("time", ""))[:5]
            mt = str(m.get("msg_type", "0"))
            if mt == "1":
                kind = "sys"
            elif mt == "2":
                kind = "pm"
            else:
                kind = "me" if user == self.nick else "msg"
            mention = (kind == "msg" and bool(self.nick)
                       and self.nick.lower() in text.lower())
            new_lines += self.add_entry(kind, user, text, tm, mention)
            if kind == "pm" and not user.startswith("To "):
                self.last_pm = user
            if kind in ("msg", "pm") and not user.startswith("To "):
                new_msgs += 1
                notify = True
        if self.scroll > 0:
            self.scroll += new_lines
            self.scroll_unread += new_msgs
        if notify and not self.first_batch:
            self.notify()

    # --- salas e comandos
    def switch_room(self, room, force=False):
        if room == self.room and not force:
            return
        self.room = room
        self.room_idx = ROOMS.index(room)
        self.cfg["room"] = room
        save_config(self.cfg)
        self.entries.clear()
        self.scroll = 0
        self.scroll_unread = 0
        self.unread.pop(room, None)
        self.first_batch = True
        self.gen = self.net.change_room(room)
        self.local(tr("joining", room))

    def enter_room(self, idx):
        idx = max(0, min(len(ROOMS) - 1, idx))
        self.room_idx = idx
        self.buf = ""
        self.cur = 0
        self.switch_room(ROOMS[idx], force=True)
        self.set_mode("chat")

    def go_rooms(self):
        self.buf = ""
        self.cur = 0
        self.sel = self.room_idx
        self.set_mode("rooms")

    def set_nick(self, text):
        if not valid_nick(text):
            self.add_entry("sys", "", tr("nick_bad"))
            return
        first_run = (self.mode == "nick")
        self.nick = text
        self.local(tr("registering", text))
        self.net.set_nick(text)
        if first_run:
            self.set_mode("rooms")

    def save_profile(self, text):
        parts = text.split(",", 2)
        if len(parts) != 3:
            self.status = tr("prof_fmt_err")
            return
        self.cfg["age"] = safe_text(parts[0].strip())[:6] or "??"
        self.cfg["country"] = safe_text(parts[1].strip())[:20] or "??"
        self.cfg["bio"] = safe_text(parts[2].strip())[:60] or "No bio."
        save_config(self.cfg)
        self.net.push_profile()
        self.status = tr("saved")
        self.buf = ""
        self.cur = 0

    def reply_pm(self, text=""):
        """/r [texto] ou Ctrl+R: prepara (ou envia) resposta ao último PM."""
        if not self.last_pm:
            self.local(tr("no_pm"))
            return
        if text:
            self.net.send("/msg %s %s" % (self.last_pm, text))
            self.scroll = 0
        else:
            self.buf = "/msg %s " % self.last_pm
            self.cur = len(self.buf)

    def sound_cmd(self, arg):
        a = arg.lower().split()
        n = len(self.sound.players)
        if a and a[0] == "test":
            self.sound.test()
        elif a and a[0] == "use" and len(a) > 1 and a[1].isdigit():
            i = int(a[1])
            if 0 <= i <= n:
                self.cfg["sound_player"] = i
                save_config(self.cfg)
                if i == 0:
                    self.local(tr("snd_auto"))
                else:
                    self.local(tr("snd_player", self.sound.players[i - 1][0]))
                self.sound.play(force=True)
            else:
                self.local(tr("snd_badidx", n))
        else:
            if a and a[0] in ("on", "off"):
                self.sound_on = (a[0] == "on")
            else:
                self.sound_on = not self.sound_on
            self.cfg["sound"] = self.sound_on
            save_config(self.cfg)
            if self.sound_on:
                if self.sound.play(force=True):
                    self.local(tr("snd_on"))
                else:
                    self.local(tr("snd_on_noplayer"))
            else:
                self.local(tr("snd_off"))

    def dim_cmd(self, arg):
        a = arg.lower().split()
        if not a:
            self.local(tr("bl_lbl") + self.power.describe())
            return
        if a[0] == "off":
            self.cfg["dim_secs"] = 0
            self.power.wake()
        elif a[0] == "level" and len(a) > 1 and a[1].isdigit():
            self.cfg["dim_level"] = max(1, min(100, int(a[1])))
        elif a[0].isdigit():
            self.cfg["dim_secs"] = max(10, int(a[0]))
        else:
            self.local(tr("dim_usage"))
            return
        save_config(self.cfg)
        self.local(tr("bl_lbl") + self.power.describe())

    def led_cmd(self, arg):
        a = arg.lower().strip()
        if a == "test":
            self.led.blink(report=True)
            return
        if a in ("on", "off"):
            self.led_on = (a == "on")
        else:
            self.led_on = not self.led_on
        self.cfg["led"] = self.led_on
        save_config(self.cfg)
        self.local(tr("led_state", tr("on") if self.led_on else tr("off")))

    def command(self, text):
        parts = text.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd in SERVER_CMDS:
            self.net.send(text)
        elif cmd == "/help":
            for k in HELP_KEYS:
                self.local(tr(k))
        elif cmd == "/me":
            self.buf = ""
            self.cur = 0
            self.status = ""
            self.profile_from = "chat"
            self.set_mode("profile")
        elif cmd == "/settings":
            self.set_mode("settings")
        elif cmd == "/r":
            self.reply_pm(arg)
        elif cmd == "/room":
            match = [r for r in ROOMS if arg and r.lower().startswith(arg.lower())]
            if match:
                self.switch_room(match[0])
            else:
                self.local(tr("rooms_lbl") + ", ".join(ROOMS))
        elif cmd == "/rooms":
            self.net.request_rooms()
        elif cmd == "/nick":
            if arg:
                self.set_nick(arg)
            else:
                self.local(tr("nick_usage"))
        elif cmd == "/clear":
            self.entries.clear()
            self.scroll = 0
            self.scroll_unread = 0
        elif cmd == "/time":
            self.show_time = not self.show_time
            self.cfg["show_time"] = self.show_time
            save_config(self.cfg)
            self.rebuild_lines()
        elif cmd == "/sound":
            self.sound_cmd(arg)
        elif cmd == "/dim":
            self.dim_cmd(arg)
        elif cmd == "/led":
            self.led_cmd(arg)
        elif cmd == "/bat":
            b = self.power.battery()
            if b:
                self.local(tr("bat", b[0], tr("charging") if b[1] else ""))
            else:
                self.local(tr("bat_none"))
        elif cmd == "/set":
            p = arg.split(None, 1)
            if len(p) == 2 and p[0].lower() in ("age", "country", "bio"):
                self.cfg[p[0].lower()] = safe_text(p[1])[:60]
                save_config(self.cfg)
                self.net.push_profile()
            else:
                self.local(tr("set_usage"))
        elif cmd == "/lang":
            if arg.lower()[:2] in ("en", "pt"):
                set_lang(arg)
                self.cfg["lang"] = LANG
                save_config(self.cfg)
                self.local(tr("lang_set"))
            else:
                self.local(tr("lang_usage"))
        elif cmd in ("/quit", "/exit"):
            self.running = False
        else:
            self.local(tr("unknown_cmd", cmd))

    def submit(self):
        text = self.buf.strip()
        self.buf = ""
        self.cur = 0
        if not text:
            return
        if self.mode == "nick":
            self.set_nick(text)
            return
        if self.mode == "profile":
            self.save_profile(text)
            return
        self.hist.append(text)
        self.hist = self.hist[-50:]
        self.hist_i = len(self.hist)
        if text.startswith("/"):
            self.command(text)
            return
        self.net.send(text[:MAX_MSG])
        self.scroll = 0
        self.scroll_unread = 0

    # --- teclado
    def edit(self, a, limit):
        """Edição da linha de texto comum a todos os ecrãs. True se tratou a tecla."""
        kind = a[0]
        if kind == "char":
            if len(self.buf) < limit:
                self.buf = self.buf[:self.cur] + a[1] + self.buf[self.cur:]
                self.cur += 1
            return True
        if kind == "ctrl":
            l = a[1]
            if l == "U":
                self.buf = ""
                self.cur = 0
            elif l == "A":
                self.cur = 0
            elif l == "E":
                self.cur = len(self.buf)
            else:
                return False
            return True
        if kind == "key":
            k = a[1]
            if k == "BACKSPACE":
                if self.cur > 0:
                    self.buf = self.buf[:self.cur - 1] + self.buf[self.cur:]
                    self.cur -= 1
            elif k == "DELETE":
                self.buf = self.buf[:self.cur] + self.buf[self.cur + 1:]
            elif k == "LEFT":
                self.cur = max(0, self.cur - 1)
            elif k == "RIGHT":
                self.cur = min(len(self.buf), self.cur + 1)
            else:
                return False
            return True
        return False

    def nav_dir(self, a):
        """Direção de navegação nos menus: setas (Fn), teclas aprendidas, ; . , / e Tab."""
        if a[0] == "key":
            if a[1] in NAV_DIRS:
                return a[1]
            if a[1] == "TAB":
                return "DOWN"
            if a[1] == "BACKTAB":
                return "UP"
        elif a[0] == "char" and a[1] in NAV_CHARS:
            return NAV_CHARS[a[1]]
        return None

    def keys_rooms(self, a):
        d = self.nav_dir(a)
        n = len(ROOMS) + 1
        if d == "UP":
            self.sel = (self.sel - 1) % n
        elif d == "DOWN":
            self.sel = (self.sel + 1) % n
        elif a[0] == "key" and a[1] == "ENTER":
            if self.sel >= len(ROOMS):
                self.set_mode("settings")
            else:
                self.enter_room(self.sel)
        elif a[0] == "char":
            c = a[1]
            if c in ("1", "2", "3"):
                self.enter_room(int(c) - 1)
            elif c.lower() == "s":
                self.set_mode("settings")

    # --- definições
    def set_value(self, item):
        onoff = lambda v: tr("on" if v else "off").upper()
        if item == "sound":
            return onoff(self.sound_on)
        if item == "player":
            i = int(self.cfg.get("sound_player", 0) or 0)
            pl = self.sound.players
            return tr("v_auto") if i <= 0 or i > len(pl) else pl[i - 1][0]
        if item == "dim":
            ds = int(self.cfg.get("dim_secs", 60) or 0)
            return tr("off").upper() if ds <= 0 else "%d s" % ds
        if item == "dim_lvl":
            return "%d%%" % int(self.cfg.get("dim_level", 10) or 10)
        if item == "led":
            return onoff(self.led_on)
        if item == "time":
            return onoff(self.show_time)
        if item == "lang":
            return "English" if LANG == "en" else "Português"
        if item == "profile":
            return "%s, %s" % (self.cfg.get("age", "??"), self.cfg.get("country", "??"))
        if item == "nick":
            return self.nick[:8]
        if item == "navkeys":
            return tr("v_learned") if self.kb.nav else tr("v_default")
        if item == "about":
            return "v" + VERSION
        return ""

    def set_change(self, item, d):
        """d: ENTER, LEFT ou RIGHT."""
        step = -1 if d == "LEFT" else 1
        if item == "sound":
            self.sound_on = not self.sound_on
            self.cfg["sound"] = self.sound_on
            if self.sound_on:
                self.sound.play(force=True)
        elif item == "player":
            n = len(self.sound.players)
            cur = int(self.cfg.get("sound_player", 0) or 0)
            self.cfg["sound_player"] = (cur + step) % (n + 1)
            self.sound.play(force=True)
        elif item == "test_snd":
            self.sound.test()
            return
        elif item == "dim":
            cur = int(self.cfg.get("dim_secs", 60) or 0)
            i = DIM_STEPS.index(cur) if cur in DIM_STEPS else 2
            self.cfg["dim_secs"] = DIM_STEPS[(i + step) % len(DIM_STEPS)]
            if self.cfg["dim_secs"] == 0:
                self.power.wake()
        elif item == "dim_lvl":
            cur = int(self.cfg.get("dim_level", 10) or 10)
            self.cfg["dim_level"] = max(5, min(60, (cur // 5) * 5 + 5 * step))
        elif item == "led":
            self.led_on = not self.led_on
            self.cfg["led"] = self.led_on
            if self.led_on:
                self.led.blink(report=False)
        elif item == "test_led":
            self.led.blink(report=True)
            return
        elif item == "time":
            self.show_time = not self.show_time
            self.cfg["show_time"] = self.show_time
            self.rebuild_lines()
        elif item == "lang":
            set_lang("pt" if LANG == "en" else "en")
            self.cfg["lang"] = LANG
        elif item == "profile":
            if d == "ENTER":
                self.buf = ""
                self.cur = 0
                self.status = ""
                self.profile_from = "settings"
                self.set_mode("profile")
            return
        elif item == "nick":
            if d == "ENTER":
                self.buf = ""
                self.cur = 0
                self.set_mode("nick")
            return
        elif item == "navkeys":
            if d == "ENTER":
                self.learn = {"step": 0, "codes": {}}
                self.set_mode("learn")
            elif self.kb.nav:
                self.cfg.pop("nav", None)
                self.kb.set_nav(None)
                self.local(tr("learn_reset"))
                save_config(self.cfg)
            return
        elif item == "shortcuts":
            self.open_info(tr("set_shortcuts"), [tr("sc_%d" % i) for i in range(1, 12)])
            return
        elif item == "commands":
            self.open_info(tr("set_commands"), [tr(k) for k in HELP_KEYS])
            return
        elif item == "about":
            self.open_info(tr("set_about"), [
                "URC v%s" % VERSION,
                tr("about_server", self.cfg["server"].replace("https://", "")),
                tr("about_cfg", CONF_DIR), tr("about_log", LOG_PATH)])
            return
        save_config(self.cfg)

    def open_info(self, title, lines):
        import textwrap
        out = []
        for ln in lines:
            out.extend(textwrap.wrap(ln, max(10, self.cols - 1), subsequent_indent="  ") or [""])
        self.info_title, self.info_lines, self.info_scroll = title, out, 0
        self.set_mode("info")

    def keys_settings(self, a):
        d = self.nav_dir(a)
        n = len(SET_ITEMS)
        if d == "UP":
            self.set_idx = (self.set_idx - 1) % n
        elif d == "DOWN":
            self.set_idx = (self.set_idx + 1) % n
        elif d in ("LEFT", "RIGHT"):
            self.set_change(SET_ITEMS[self.set_idx], d)
        elif a[0] == "key" and a[1] == "ENTER":
            self.set_change(SET_ITEMS[self.set_idx], "ENTER")

    def keys_info(self, a):
        d = self.nav_dir(a)
        vis = (H - 19 - 18) // LINE_H
        top = max(0, len(self.info_lines) - vis)
        if d in ("UP", "LEFT"):
            self.info_scroll = max(0, self.info_scroll - 1)
        elif d in ("DOWN", "RIGHT"):
            self.info_scroll = min(top, self.info_scroll + 1)

    def keys_learn(self, a):
        if a[0] != "raw":
            return
        code = a[1]
        codes = self.learn["codes"]
        if code in codes.values():
            self.local(tr("learn_dup"))
            return
        step = self.learn["step"]
        codes[NAV_DIRS[step]] = code
        self.learn["step"] = step + 1
        if self.learn["step"] >= len(NAV_DIRS):
            self.cfg["nav"] = dict(codes)
            save_config(self.cfg)
            self.kb.set_nav(self.cfg["nav"])
            self.set_mode("settings")
            self.local(tr("learn_done"))

    def keys_chat(self, a):
        if self.edit(a, MAX_MSG):
            return
        if a[0] == "ctrl":
            l = a[1]
            if l == "P" and self.hist and self.hist_i > 0:
                self.hist_i -= 1
                self.buf = self.hist[self.hist_i]
                self.cur = len(self.buf)
            elif l == "N" and self.hist:
                if self.hist_i < len(self.hist) - 1:
                    self.hist_i += 1
                    self.buf = self.hist[self.hist_i]
                else:
                    self.hist_i = len(self.hist)
                    self.buf = ""
                self.cur = len(self.buf)
            elif l == "R":
                self.reply_pm()
            elif l == "L":
                self.entries.clear()
                self.scroll = 0
                self.scroll_unread = 0
        elif a[0] == "key":
            k = a[1]
            if k == "UP":
                self.scroll += 2
            elif k == "DOWN":
                self.scroll = max(0, self.scroll - 2)
                if self.scroll == 0:
                    self.scroll_unread = 0
            elif k == "ENTER":
                self.submit()
            elif k in ("TAB", "BACKTAB") and self.mode == "chat":
                i = ROOMS.index(self.room) if self.room in ROOMS else 0
                i = (i + (1 if k == "TAB" else -1)) % len(ROOMS)
                self.switch_room(ROOMS[i])

    def keys_profile(self, a):
        if self.edit(a, 60):
            return
        if a[0] == "key" and a[1] == "ENTER":
            self.submit()

    def on_esc_tap(self):
        if self.mode == "chat":
            if self.buf:
                self.buf = ""
                self.cur = 0
            else:
                self.go_rooms()
        elif self.mode == "profile":
            self.buf = ""
            self.cur = 0
            self.status = ""
            self.set_mode(self.profile_from)
        elif self.mode == "nick":
            self.buf = ""
            self.cur = 0
            if self.nick:
                self.set_mode("settings")
        elif self.mode == "settings":
            self.go_rooms()
        elif self.mode in ("info", "learn"):
            self.set_mode("settings")

    def on_action(self, a, now):
        kind = a[0]
        if kind == "esc_down":
            self.esc_t = now
            return
        if kind == "esc_up":
            if self.esc_t and now - self.esc_t < 1.0:
                self.on_esc_tap()
            self.esc_t = None
            return
        self.last_key = now
        self.blink = True
        self.last_blink = now
        if self.mode == "rooms":
            self.keys_rooms(a)
        elif self.mode == "settings":
            self.keys_settings(a)
        elif self.mode == "info":
            self.keys_info(a)
        elif self.mode == "learn":
            self.keys_learn(a)
        elif self.mode == "profile":
            self.keys_profile(a)
        else:
            self.keys_chat(a)

    # --- desenho
    def text(self, s, color, x, y, big=False):
        """Escreve texto e devolve o x onde terminou."""
        if not s:
            return x
        font = self.scr.font_big if big else self.scr.font
        img = font.render(s, True, color)
        self.scr.surf.blit(img, (x, y))
        return x + img.get_width()

    def stars_at(self, x, y, big=False):
        n = max(1, min(int(self.stars or 1), 5))
        x = self.text("★" * n, AMBER, x, y, big)
        return self.text("☆" * (5 - n), DIM, x, y, big)

    def bar_right(self):
        """Bolinha de estado, bateria, aviso de ligação e modificadores.
        Devolve o x onde começa o que está à direita (limite para o resto da barra)."""
        s = self.scr.surf
        font = self.scr.font
        dot = {"online": (0, 255, 120), "connecting": YELLOW,
               "offline": RED, "banned": RED}.get(self.state, GREY)
        pygame.draw.circle(s, dot, (W - 9, 8), 4)
        right = W - 20
        b = self.power.battery()
        if b:
            pct, chg = b
            color = GREEN if chg else (RED if pct < 15 else (AMBER if pct < 30 else GREY))
            img = font.render(("+%d%%" if chg else "%d%%") % pct, True, color)
            right -= img.get_width()
            s.blit(img, (right, 1))
            right -= 6
        label = {"connecting": tr("st_connecting"), "offline": tr("st_offline"),
                 "banned": tr("st_banned")}.get(self.state, "")
        if label:
            img = font.render(label, True, RED)
            right -= img.get_width()
            s.blit(img, (right, 1))
            right -= 6
        mods = []
        for g, name in (("shift", "SH"), ("sym", "SYM"), ("fn", "FN"),
                        ("ctrl", "CTL"), ("alt", "ALT")):
            if self.kb.active(g):
                mods.append(name)
        if mods:
            img = font.render(" ".join(mods), True, YELLOW)
            right -= img.get_width()
            s.blit(img, (right, 1))
            right -= 6
        return right

    def unread_tag(self):
        parts = ["%s%d" % (r[0], self.unread[r]) for r in ROOMS
                 if r != self.room and self.unread.get(r)]
        if self.pm_unread:
            parts.append("PM%d" % self.pm_unread)
        return " ".join(parts)

    def draw_input(self, prefix, pcolor):
        s = self.scr.surf
        cw = self.scr.cw
        pygame.draw.line(s, GREY, (0, H - 19), (W, H - 19))
        avail = max(1, self.cols - len(prefix))
        start = max(0, self.cur - avail + 1)
        shown = self.buf[start:start + avail]
        self.text(prefix, pcolor, 4, H - 16)
        self.text(shown, WHITE, 4 + len(prefix) * cw, H - 16)
        if self.blink:
            cx = 4 + (len(prefix) + self.cur - start) * cw
            pygame.draw.rect(s, YELLOW, (cx, H - 16 + 12, cw, 2))

    def draw_chat(self):
        s = self.scr.surf
        cw = self.scr.cw
        pygame.draw.rect(s, BAR, (0, 0, W, 16))
        limit = self.bar_right()
        if self.mode == "nick":
            self.text(tr("nick_title"), WHITE, 4, 1)
        else:
            x = self.text("#" + self.room, WHITE, 4, 1) + cw
            x = self.stars_at(x, 1) + cw
            x = self.text("%dpts" % self.rep, (170, 200, 255), x, 1) + cw
            tag = self.unread_tag()
            if tag and x + len(tag) * cw < limit:
                self.text(tag, AMBER, x, 1)

        all_lines = [ln for e in self.entries for ln in e["lines"]]
        max_scroll = max(0, len(all_lines) - self.rows)
        self.scroll = max(0, min(self.scroll, max_scroll))
        if self.scroll == 0:
            self.scroll_unread = 0
        end = len(all_lines) - self.scroll
        visible = all_lines[max(0, end - self.rows):end]
        y = 19
        for line in visible:
            x = 4
            for color, txt in line:
                if txt.strip():
                    self.text(txt, color, x, y)
                x += len(txt) * cw
            y += LINE_H
        if self.scroll > 0:
            label = (tr("new_n", self.scroll_unread)) if self.scroll_unread else ("^%d" % self.scroll)
            img = self.scr.font.render(label, True, YELLOW)
            ry = 19 + (self.rows - 1) * LINE_H
            pygame.draw.rect(s, BG, (W - img.get_width() - 6, ry,
                                     img.get_width() + 6, LINE_H))
            s.blit(img, (W - img.get_width() - 4, ry))
        if self.mode == "nick":
            self.draw_input("nick> ", YELLOW)
        else:
            self.draw_input("> ", GREEN)

    def draw_rooms(self):
        s = self.scr.surf
        pygame.draw.rect(s, BAR, (0, 0, W, 16))
        x = self.text("URC | %s | " % (self.nick[:8] or "?"), WHITE, 4, 1)
        self.stars_at(x, 1)
        self.bar_right()
        cwb = self.scr.cwb
        for i in range(len(ROOMS) + 1):
            y = 21 + i * 26
            sel = (i == self.sel)
            if sel:
                pygame.draw.rect(s, SEL_BG, (8, y - 3, W - 16, 24))
            if i == len(ROOMS):
                color = AMBER if sel else GREY
                self.text(("▶ " if sel else "  ") + "⚙ " + tr("settings_row"),
                          color, 14, y, big=True)
                continue
            room = ROOMS[i]
            color = AMBER if sel else CYAN
            label = ("▶ #" if sel else "  #") + room
            self.text(label, color, 14, y, big=True)
            cnt = "[%s]" % self.counts.get(room, 0)
            cx = W - 14 - len(cnt) * cwb
            self.text(cnt, GREEN if sel else GREY, cx, y, big=True)
            n = self.unread.get(room, 0)
            if n:
                badge = "+%d" % n
                self.text(badge, AMBER if not sel else WHITE,
                          cx - (len(badge) + 1) * cwb, y, big=True)
        if self.pm_unread:
            who = self.last_pm or "?"
            self.text(tr("pm_new", who[:8], self.pm_unread), MAGENTA, 14, 122)
        self.text(tr("rooms_hint1"), GREY, 4, H - 30)
        self.text(tr("rooms_hint2"), GREY, 4, H - 16)

    def draw_settings(self):
        s = self.scr.surf
        pygame.draw.rect(s, BAR, (0, 0, W, 16))
        self.text(tr("set_title"), WHITE, 4, 1)
        self.bar_right()
        vis = 7
        n = len(SET_ITEMS)
        top = max(0, min(self.set_idx - 3, n - vis))
        cw = self.scr.cw
        for row in range(vis):
            i = top + row
            if i >= n:
                break
            item = SET_ITEMS[i]
            y = 19 + row * 16
            sel = (i == self.set_idx)
            if sel:
                pygame.draw.rect(s, SEL_BG, (4, y - 1, W - 8, 16))
            self.text(("▶ " if sel else "  ") + tr("set_" + item), AMBER if sel else CYAN, 6, y)
            val = self.set_value(item)
            if val:
                self.text(val, WHITE if sel else GREEN, W - 8 - len(val) * cw, y)
        if n > vis:
            frac = top / float(n - vis)
            pygame.draw.rect(s, DIM, (W - 3, 19, 2, vis * 16))
            pygame.draw.rect(s, AMBER, (W - 3, 19 + int(frac * (vis * 16 - 14)), 2, 14))
        msg, until = self.toast
        if msg and time.time() < until:
            self.text(msg[:self.cols], AMBER, 4, H - 30)
        self.text(tr("set_hint"), GREY, 4, H - 16)

    def draw_info(self):
        s = self.scr.surf
        pygame.draw.rect(s, BAR, (0, 0, W, 16))
        self.text(self.info_title, WHITE, 4, 1)
        self.bar_right()
        vis = (H - 19 - 18) // LINE_H
        for row, ln in enumerate(self.info_lines[self.info_scroll:self.info_scroll + vis]):
            self.text(ln, WHITE if not ln.startswith("  ") else GREY, 4, 20 + row * LINE_H)
        if len(self.info_lines) > vis:
            top = max(1, len(self.info_lines) - vis)
            frac = self.info_scroll / float(top)
            pygame.draw.rect(s, DIM, (W - 3, 19, 2, vis * LINE_H))
            pygame.draw.rect(s, AMBER, (W - 3, 19 + int(frac * (vis * LINE_H - 14)), 2, 14))
        self.text(tr("info_hint"), GREY, 4, H - 16)

    def draw_learn(self):
        s = self.scr.surf
        pygame.draw.rect(s, BAR, (0, 0, W, 16))
        self.text(tr("learn_title"), WHITE, 4, 1)
        self.bar_right()
        step = self.learn.get("step", 0)
        done = [NAV_DIRS[i] for i in range(min(step, 4))]
        y = 26
        for i, dname in enumerate(NAV_DIRS):
            mark = "✓ " if dname in done else ("▶ " if i == step else "  ")
            col = GREEN if dname in done else (AMBER if i == step else DIM)
            self.text(mark + tr("learn_dir_" + dname), col, 14, y, big=True)
            y += 22
        if step < 4:
            self.text(tr("learn_press", tr("learn_dir_" + NAV_DIRS[step]))[:self.cols], WHITE, 4, 118)
        msg, until = self.toast
        if msg and time.time() < until:
            self.text(msg[:self.cols], AMBER, 4, H - 30)
        self.text(tr("learn_hint"), GREY, 4, H - 16)

    def draw_profile(self):
        pygame.draw.rect(self.scr.surf, BAR, (0, 0, W, 16))
        self.text(tr("prof_title"), WHITE, 4, 1)
        self.bar_right()
        self.text(tr("prof_format"), GREY, 4, 24)
        self.text(tr("prof_example"), DIM, 4, 38)
        cur = "%s,%s,%s" % (self.cfg.get("age", "??"), self.cfg.get("country", "??"),
                            self.cfg.get("bio", ""))
        self.text(tr("prof_current"), CYAN, 4, 62)
        self.text(cur[:self.cols], WHITE, 4, 76)
        self.text(self.status[:self.cols], AMBER, 4, 102)
        self.text(tr("prof_hint"), GREY, 4, H - 34)
        self.draw_input("> ", GREEN)

    def draw(self):
        self.scr.surf.fill(BG)
        if self.mode == "rooms":
            self.draw_rooms()
        elif self.mode == "settings":
            self.draw_settings()
        elif self.mode == "info":
            self.draw_info()
        elif self.mode == "learn":
            self.draw_learn()
        elif self.mode == "profile":
            self.draw_profile()
        else:
            self.draw_chat()
        self.scr.present()

    # --- ciclo principal
    def run(self):
        self.local("URC %s  %s" % (VERSION, self.cfg["server"].replace("https://", "")))
        if self.mode == "nick":
            self.local(tr("welcome"))
        self.net.start()
        try:
            while self.running:
                r, _, _ = select.select([self.dev.fd], [], [], 0.1)
                now = time.time()
                if r:
                    self.wake_screen()
                    try:
                        for ev in self.dev.read():
                            a = self.kb.feed(ev)
                            self.dirty = True
                            if a:
                                self.on_action(a, now)
                    except BlockingIOError:
                        pass
                if self.pump():
                    self.dirty = True
                if self.esc_t and now - self.esc_t >= 1.0:
                    break
                if now - self.last_blink >= 0.5:
                    self.blink = not self.blink
                    self.last_blink = now
                    self.dirty = True
                ds = int(self.cfg.get("dim_secs", 60) or 0)
                if ds > 0 and not self.power.dimmed and now - self.last_active > ds:
                    self.power.dim()
                self.net.idle = (now - self.last_key) > 60
                if self.dirty:
                    self.draw()
                    self.dirty = False
        finally:
            self.net.stop()
            try:
                self.power.wake()
            except Exception:
                pass
            try:
                self.dev.ungrab()
            except Exception:
                pass
            self.scr.close()


def on_term(signum, frame):
    # deixa o 'finally' correr (repõe o brilho do ecrã)
    raise SystemExit(0)


def main():
    standalone = "--standalone" in sys.argv
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, on_term)
        except Exception:
            pass
    if standalone:
        systemctl("stop")
        time.sleep(0.6)
    try:
        cfg = load_config()
        App(cfg).run()
    except Exception:
        try:
            with open(LOG_PATH, "a") as f:
                f.write("--- %s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                          traceback.format_exc()))
        except Exception:
            pass
        raise
    finally:
        if standalone:
            systemctl("start")


if __name__ == "__main__":
    main()
