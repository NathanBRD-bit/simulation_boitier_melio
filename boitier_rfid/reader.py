#!/usr/bin/env python3
"""
Boucle de lecture RFID + suivi de presence des tags.

Deux usages :

1. Mode "apprentissage" (pour associer un tag a un instrument) :
       python reader.py --learn
   Posez une figurine a la fois, le script affiche l'UID lu et propose
   de l'associer a un instrument. Le mapping est ecrit dans tags.json.

2. Importe par server.py : la classe RfidReader tourne dans un thread de fond,
   maintient l'ensemble des instruments actuellement presents et l'etat de
   connexion du lecteur.
"""

import json
import threading
import time
from pathlib import Path

from st25r200 import ST25R200, ST25RError

BASE_DIR = Path(__file__).parent
TAGS_FILE = BASE_DIR / "tags.json"


# ---------------------------------------------------------------------- #
# Mapping tag -> instrument (tags.json)
# ---------------------------------------------------------------------- #
def load_mapping():
    """Renvoie un dict { UID_HEX: nom_instrument }."""
    if not TAGS_FILE.exists():
        return {}
    try:
        data = json.loads(TAGS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    raw = data.get("instruments", data)  # tolere les deux formats
    return {k.upper(): v for k, v in raw.items()}


def save_mapping(mapping):
    payload = {"instruments": mapping}
    TAGS_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# ---------------------------------------------------------------------- #
# Lecteur en thread de fond
# ---------------------------------------------------------------------- #
class RfidReader(threading.Thread):
    """
    Lit les tags en continu et expose :
      - .instruments  : set des instruments presents (mappes via tags.json)
      - .uids         : set des UID bruts presents
      - .connected    : bool, lecteur joignable ou non
      - .last_error   : derniere erreur (str) le cas echeant
    """

    def __init__(self, port=None, baudrate=921600, poll_interval=0.2,
                 debug=False):
        super().__init__(daemon=True)
        self.port = port
        self.baudrate = baudrate
        self.poll_interval = poll_interval
        self.debug = debug

        self._lock = threading.Lock()
        self._instruments = set()
        self._uids = set()
        self.connected = False
        self.last_error = None
        self._stop = threading.Event()
        self._mapping = load_mapping()

    # --- accesseurs thread-safe --- #
    @property
    def instruments(self):
        with self._lock:
            return set(self._instruments)

    @property
    def uids(self):
        with self._lock:
            return set(self._uids)

    def reload_mapping(self):
        self._mapping = load_mapping()

    def snapshot(self):
        with self._lock:
            return {
                "connected": self.connected,
                "instruments": sorted(self._instruments),
                "uids": sorted(self._uids),
                "error": self.last_error,
            }

    def stop(self):
        self._stop.set()

    # --- boucle principale --- #
    def run(self):
        while not self._stop.is_set():
            reader = None
            try:
                reader = ST25R200(port=self.port, baudrate=self.baudrate,
                                  debug=self.debug)
                reader.open()
                reader.nfc_initialize()
                self.port = reader.port
                with self._lock:
                    self.connected = True
                    self.last_error = None
                self._poll_loop(reader)
            except (ST25RError, OSError) as e:
                with self._lock:
                    self.connected = False
                    self.last_error = str(e)
                    self._instruments.clear()
                    self._uids.clear()
                # On retente la connexion apres une pause.
                self._stop.wait(2.0)
            finally:
                if reader:
                    reader.close()

    def _poll_loop(self, reader):
        while not self._stop.is_set():
            uids = set(reader.poll())
            instruments = {
                self._mapping[u] for u in uids if u in self._mapping
            }
            with self._lock:
                self._uids = uids
                self._instruments = instruments
            self._stop.wait(self.poll_interval)


# ---------------------------------------------------------------------- #
# Mode apprentissage (CLI interactif)
# ---------------------------------------------------------------------- #
def learn_mode(port=None, baudrate=921600, debug=False):
    print("=" * 56)
    print(" Mode apprentissage des tags RFID")
    print("=" * 56)
    print("Posez UNE figurine a la fois sur l'antenne.")
    print("Le script lit l'UID et vous propose de l'associer a un")
    print("instrument. Ctrl+C pour quitter.\n")

    mapping = load_mapping()
    if mapping:
        print("Mapping actuel :")
        for uid, instr in mapping.items():
            print(f"   {uid}  ->  {instr}")
        print()

    try:
        reader = ST25R200(port=port, baudrate=baudrate, debug=debug)
        reader.open()
        reader.nfc_initialize()
    except ST25RError as e:
        print("ERREUR :", e)
        return

    print(f"Lecteur connecte sur {reader.port}. En attente d'un tag...\n")
    seen_this_session = set()
    try:
        while True:
            uids = reader.poll()
            for uid in uids:
                if uid in seen_this_session:
                    continue
                seen_this_session.add(uid)
                current = mapping.get(uid)
                if current:
                    print(f"Tag {uid} deja associe a '{current}'.")
                    ans = input("  Nouveau nom (Entree = garder) : ").strip()
                else:
                    print(f"Nouveau tag detecte : {uid}")
                    ans = input("  Associer a l'instrument : ").strip()
                if ans:
                    mapping[uid] = ans.lower()
                    save_mapping(mapping)
                    print(f"  -> enregistre : {uid} = {ans.lower()}\n")
                else:
                    print()
            # quand on retire le tag, on autorise une nouvelle detection
            if not uids:
                seen_this_session.clear()
            time.sleep(0.25)
    except KeyboardInterrupt:
        print("\nMapping final enregistre dans", TAGS_FILE)
    finally:
        reader.close()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Lecteur RFID ST25R200")
    ap.add_argument("--learn", action="store_true",
                    help="mode apprentissage : associer les tags aux instruments")
    ap.add_argument("--port", default=None, help="port serie (ex: COM4)")
    ap.add_argument("--baud", type=int, default=921600, help="baudrate (defaut 921600)")
    ap.add_argument("--debug", action="store_true", help="affiche les trames serie")
    args = ap.parse_args()

    if args.learn:
        learn_mode(port=args.port, baudrate=args.baud, debug=args.debug)
    else:
        # Affichage simple de l'inventaire en continu.
        r = RfidReader(port=args.port, baudrate=args.baud, debug=args.debug)
        r.start()
        try:
            while True:
                snap = r.snapshot()
                state = "OK " if snap["connected"] else "...."
                print(f"[{state}] tags={snap['uids']} instruments={snap['instruments']}"
                      + (f"  err={snap['error']}" if snap["error"] else ""))
                time.sleep(0.5)
        except KeyboardInterrupt:
            r.stop()
