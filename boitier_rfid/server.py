#!/usr/bin/env python3
"""
Serveur du boitier musical pilote par RFID.

Lance en un seul processus :
  - le serveur web (page + audio)
  - la source RFID en thread de fond, au choix :
      --source esp32     (defaut) boitier ESP32 + 5 lecteurs PN532 (esp32_source.Esp32Reader)
      --source st25r200  ancien kit STEVAL-25R200SA (reader.RfidReader)

Endpoints :
  GET /api/manifest  -> liste des melodies / instruments (lus dans ../audio)
  GET /api/tags      -> etat du lecteur + instruments actuellement poses

Les fichiers audio sont servis depuis le dossier ../audio de l'app existante
(pas de duplication). Lancement :  python server.py
"""

import json
import argparse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, unquote

from reader import RfidReader
from esp32_source import Esp32Reader, ESP32_BAUD

PORT = 8001  # different de l'app d'origine (8000) pour pouvoir lancer les deux

APP_DIR = Path(__file__).resolve().parent          # absolu, independant du cwd
AUDIO_DIR = (APP_DIR.parent / "audio").resolve()   # reutilise l'audio existant

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".mp3": "audio/mpeg",
    ".ico": "image/x-icon",
}

reader = None  # instance globale, definie dans main()


def _slug_to_name(slug):
    return slug.replace("-", " ").title()


def build_manifest():
    melodies = []
    if AUDIO_DIR.exists():
        for folder in sorted(AUDIO_DIR.iterdir()):
            if not folder.is_dir():
                continue
            instruments = sorted(
                f.stem for f in folder.iterdir() if f.suffix.lower() == ".mp3"
            )
            if not instruments:
                continue
            name_file = folder / "name.txt"
            name = (name_file.read_text(encoding="utf-8").strip()
                    if name_file.exists() else _slug_to_name(folder.name))
            melodies.append({
                "id": folder.name,
                "name": name,
                "instruments": instruments,
            })
    return {"melodies": melodies}


class Handler(BaseHTTPRequestHandler):
    # Seuls ces fichiers web sont servis (pas le code source .py, tags.json...).
    STATIC_EXT = {".html", ".js", ".css", ".ico", ".png", ".svg",
                  ".jpg", ".jpeg", ".woff", ".woff2"}

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/manifest":
            return self._json(build_manifest())
        if path == "/api/tags":
            snap = reader.snapshot() if reader else {
                "connected": False, "instruments": [], "uids": [], "error": None}
            return self._json(snap)
        if path.startswith("/audio/"):
            return self._serve_audio(path)
        return self._serve_static(path)

    # --- helpers --- #
    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _within(base, target):
        try:
            target.relative_to(base)
            return True
        except ValueError:
            return False

    def _serve_audio(self, path):
        rel = unquote(path[len("/audio/"):])
        target = (AUDIO_DIR / rel).resolve()
        if not self._within(AUDIO_DIR, target) or not target.is_file():
            return self._not_found()
        self._send_file(target)

    def _serve_static(self, path):
        rel = unquote(path.lstrip("/")) or "index.html"
        target = (APP_DIR / rel).resolve()
        if target.is_dir():
            target = (target / "index.html").resolve()
        # doit rester dans le dossier de l'app
        if not self._within(APP_DIR, target):
            return self._not_found()
        if target.suffix.lower() not in self.STATIC_EXT:
            return self._not_found()
        if not target.is_file():
            return self._not_found()
        self._send_file(target)

    # Fichiers d'interface : jamais mis en cache, sinon un F5 peut rejouer
    # une ancienne version du code (bug deja vu : correctif invisible).
    NO_CACHE_EXT = {".html", ".js", ".css"}

    def _send_file(self, target):
        ctype = CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if target.suffix.lower() in self.NO_CACHE_EXT:
            self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _not_found(self):
        self.send_response(404)
        self.end_headers()

    def log_message(self, fmt, *args):
        msg = args[0] if args else ""
        if "/api/tags" in msg:  # ne pas noyer la console avec le polling
            return
        if not any(ext in msg for ext in (".css", ".js", ".mp3", ".ico")):
            super().log_message(fmt, *args)


def main():
    global reader
    ap = argparse.ArgumentParser(description="Boitier musical RFID")
    ap.add_argument("--source", choices=["esp32", "st25r200"], default="esp32",
                    help="esp32 = boitier ESP32 + PN532 (defaut), st25r200 = ancien kit ST")
    ap.add_argument("--port", default=None, help="port serie (ex: COM5), detecte sinon")
    ap.add_argument("--baud", type=int, default=None,
                    help="baudrate (defaut : 115200 pour esp32, 921600 pour st25r200)")
    ap.add_argument("--http-port", type=int, default=PORT)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--no-rfid", action="store_true",
                    help="lance seulement le web (sans lecteur RFID)")
    args = ap.parse_args()

    if not args.no_rfid:
        if args.source == "esp32":
            reader = Esp32Reader(port=args.port, baudrate=args.baud or ESP32_BAUD,
                                 debug=args.debug)
        else:
            reader = RfidReader(port=args.port, baudrate=args.baud or 921600,
                                debug=args.debug)
        reader.start()

    httpd = ThreadingHTTPServer(("", args.http_port), Handler)
    print(f"Boitier musical RFID  ->  http://localhost:{args.http_port}")
    print(f"Audio servi depuis    :  {AUDIO_DIR}")
    if args.no_rfid:
        print("Lecteur RFID DESACTIVE (--no-rfid)")
    else:
        if args.source == "esp32":
            print("Source RFID : boitier ESP32 (connexion automatique, 115200 bauds).")
            print("Pense a fermer le moniteur serie de l'IDE Arduino.")
        else:
            print("Source RFID : kit ST25R200 (connexion automatique).")
    print("Ctrl+C pour arreter.\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nArret.")
        if reader:
            reader.stop()


if __name__ == "__main__":
    main()