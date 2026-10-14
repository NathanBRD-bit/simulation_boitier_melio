#!/usr/bin/env python3
"""
Source RFID "ESP32" : boitier ESP32 + multiplexeur TCA9548A + 5 lecteurs PN532.

L'ESP32 (programme melio_5_lecteurs.ino) envoie sur le port serie, a 115200 bauds :
  - des lignes d'information commencant par '#'
  - un evenement JSON par ligne :
      {"reader":2,"event":"on","uid":"53:C0:FE:05:63:00:01"}   -> tag pose sur le lecteur 2
      {"reader":2,"event":"off","uid":"53:C0:FE:05:63:00:01"}  -> tag retire du lecteur 2

La classe Esp32Reader a la meme interface que reader.RfidReader (thread de fond,
snapshot(), stop()) : server.py et l'interface web fonctionnent sans autre changement.
Les UID sont normalises sans ':' (ex. 53C0FE05630001), comme dans tags.json.

Usages directs :
  python esp32_source.py            -> affiche l'etat en continu (test)
  python esp32_source.py --learn    -> associe chaque tag a un instrument (tags.json)
  python esp32_source.py --debug    -> affiche aussi les lignes brutes recues
"""

import argparse
import json
import threading
import time

import serial
from serial.tools import list_ports

from reader import load_mapping, save_mapping, TAGS_FILE

ESP32_BAUD = 115200

# Puces USB-serie courantes sur les cartes ESP32 (VID, PID)
KNOWN_USB_IDS = {
    (0x10C4, 0xEA60): "CP210x",
    (0x1A86, 0x7523): "CH340",
    (0x1A86, 0x55D4): "CH9102",
}


# ---------------------------------------------------------------------- #
# Outils
# ---------------------------------------------------------------------- #
def normalize_uid(uid):
    """'53:c0:fe:05' -> '53C0FE05' (format des cles de tags.json)."""
    return str(uid).replace(":", "").replace(" ", "").upper()


def find_esp32_port():
    """Cherche automatiquement le port COM de l'ESP32."""
    for p in list_ports.comports():
        if (p.vid, p.pid) in KNOWN_USB_IDS:
            return p.device
    return None


def open_serial(port, baudrate):
    """
    Ouvre le port SANS activer les lignes DTR/RTS : sur les cartes ESP32,
    ces lignes pilotent le reset et le mode BOOT. Les laisser inactives
    evite de bloquer la carte en reset ou en mode telechargement.
    """
    ser = serial.Serial()
    ser.port = port
    ser.baudrate = baudrate
    ser.timeout = 0.5
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


# ---------------------------------------------------------------------- #
# Lecteur en thread de fond
# ---------------------------------------------------------------------- #
class Esp32Reader(threading.Thread):
    """
    Ecoute l'ESP32 en continu et expose, via snapshot() :
      - connected   : ESP32 joignable ou non
      - instruments : instruments actuellement poses (via tags.json)
      - uids        : UID bruts actuellement poses
      - positions   : { UID: numero du lecteur }
      - volume_clicks : compteur cumule des boutons de volume (+1 / -1 par appui)
      - session     : identifiant de ce lancement (l'app se recale s'il change)
      - error       : derniere erreur le cas echeant
    """

    def __init__(self, port=None, baudrate=ESP32_BAUD, debug=False):
        super().__init__(daemon=True)
        self.port = port
        self.baudrate = baudrate
        self.debug = debug

        self._lock = threading.Lock()
        self._present = set()          # couples (numero_lecteur, uid)
        self._volume_clicks = 0        # +1 par appui "up", -1 par appui "down"
        self._session = f"{time.time():.0f}"
        self.connected = False
        self.last_error = None
        self._stop = threading.Event()

        self._mapping = load_mapping()
        self._mapping_mtime = self._tags_mtime()

    # --- mapping tags.json (recharge automatiquement s'il change) --- #
    @staticmethod
    def _tags_mtime():
        try:
            return TAGS_FILE.stat().st_mtime
        except OSError:
            return None

    def _refresh_mapping(self):
        mtime = self._tags_mtime()
        if mtime != self._mapping_mtime:
            self._mapping = load_mapping()
            self._mapping_mtime = mtime

    def reload_mapping(self):
        self._mapping = load_mapping()
        self._mapping_mtime = self._tags_mtime()

    # --- etat expose au serveur web --- #
    def snapshot(self):
        self._refresh_mapping()
        with self._lock:
            uids = sorted({uid for _, uid in self._present})
            positions = {uid: reader for reader, uid in sorted(self._present)}
            instruments = sorted({self._mapping[u] for u in uids if u in self._mapping})
            return {
                "connected": self.connected,
                "instruments": instruments,
                "uids": uids,
                "positions": positions,
                "volume_clicks": self._volume_clicks,
                "session": self._session,
                "error": self.last_error,
            }

    def stop(self):
        self._stop.set()

    # --- boucle principale : connexion + reconnexion automatique --- #
    def run(self):
        while not self._stop.is_set():
            ser = None
            try:
                port = self.port or find_esp32_port()
                if not port:
                    raise OSError("ESP32 introuvable : branche la carte, "
                                  "ou precise le port avec --port COMx")
                ser = open_serial(port, self.baudrate)
                with self._lock:
                    self.connected = True
                    self.last_error = None
                    self._present.clear()
                if self.debug:
                    print(f"[esp32] connecte sur {port}")
                self._read_loop(ser)
            except (serial.SerialException, OSError) as e:
                with self._lock:
                    self.connected = False
                    self.last_error = str(e)
                    self._present.clear()
                self._stop.wait(2.0)  # on retente toutes les 2 s
            finally:
                if ser:
                    ser.close()

    def _read_loop(self, ser):
        while not self._stop.is_set():
            raw = ser.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if self.debug:
                print("[esp32]", line)

            if line.startswith("#"):
                # L'ESP32 vient de (re)demarrer : plus aucun tag n'est connu.
                if "===" in line:
                    with self._lock:
                        self._present.clear()
                continue

            if line.startswith("{"):
                self._handle_event(line)

    def _handle_event(self, line):
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            return

        # Boutons de volume : {"event":"volume","dir":"up"|"down"}
        if evt.get("event") == "volume":
            step = {"up": 1, "down": -1}.get(evt.get("dir"), 0)
            with self._lock:
                self._volume_clicks += step
            return

        uid = normalize_uid(evt.get("uid", ""))
        if not uid:
            return
        try:
            reader = int(evt.get("reader", 0))
        except (TypeError, ValueError):
            reader = 0
        with self._lock:
            if evt.get("event") == "on":
                self._present.add((reader, uid))
            elif evt.get("event") == "off":
                self._present.discard((reader, uid))


# ---------------------------------------------------------------------- #
# Mode apprentissage (CLI interactif)
# ---------------------------------------------------------------------- #
def learn_mode(port=None, baudrate=ESP32_BAUD):
    print("=" * 56)
    print(" Mode apprentissage des tags (boitier ESP32)")
    print("=" * 56)
    print("Pose UNE figurine a la fois sur un lecteur.")
    print("Le script lit l'UID et te propose de l'associer a un")
    print("instrument. Ctrl+C pour quitter.\n")

    mapping = load_mapping()
    if mapping:
        print("Mapping actuel :")
        for uid, instr in mapping.items():
            print(f"   {uid}  ->  {instr}")
        print()

    port = port or find_esp32_port()
    if not port:
        print("ERREUR : ESP32 introuvable. Branche la carte ou utilise --port COMx.")
        return
    try:
        ser = open_serial(port, baudrate)
    except serial.SerialException as e:
        print("ERREUR :", e)
        print("Le moniteur serie de l'IDE Arduino est peut-etre ouvert : ferme-le.")
        return

    print(f"ESP32 connecte sur {port}. En attente d'un tag...\n")
    try:
        while True:
            line = ser.readline().decode("utf-8", errors="replace").strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            if evt.get("event") != "on":
                continue

            uid = normalize_uid(evt.get("uid", ""))
            current = mapping.get(uid)
            print(f"Tag {uid} detecte sur le lecteur {evt.get('reader')}.")
            if current:
                ans = input(f"  Deja associe a '{current}'. Nouveau nom (Entree = garder) : ").strip()
            else:
                ans = input("  Associer a l'instrument : ").strip()
            if ans:
                mapping[uid] = ans.lower()
                save_mapping(mapping)
                print(f"  -> enregistre : {uid} = {ans.lower()}\n")
            else:
                print()
            # Ignore les evenements recus pendant la saisie
            ser.reset_input_buffer()
    except KeyboardInterrupt:
        print("\nMapping final enregistre dans", TAGS_FILE)
    finally:
        ser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Source RFID ESP32 (5 lecteurs PN532)")
    ap.add_argument("--learn", action="store_true",
                    help="mode apprentissage : associer les tags aux instruments")
    ap.add_argument("--port", default=None, help="port serie de l'ESP32 (ex: COM5)")
    ap.add_argument("--baud", type=int, default=ESP32_BAUD)
    ap.add_argument("--debug", action="store_true", help="affiche les lignes brutes recues")
    args = ap.parse_args()

    if args.learn:
        learn_mode(port=args.port, baudrate=args.baud)
    else:
        r = Esp32Reader(port=args.port, baudrate=args.baud, debug=args.debug)
        r.start()
        try:
            while True:
                snap = r.snapshot()
                state = "OK " if snap["connected"] else "...."
                print(f"[{state}] positions={snap['positions']} instruments={snap['instruments']}"
                      f" volume_clicks={snap['volume_clicks']}"
                      + (f"  err={snap['error']}" if snap["error"] else ""))
                time.sleep(0.5)
        except KeyboardInterrupt:
            r.stop()
