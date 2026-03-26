#!/usr/bin/env python3
"""
Serveur local pour le simulateur boîtier musical.
Sert les fichiers statiques et expose GET /api/manifest.
"""
import json
import os
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

PORT = 8000
AUDIO_DIR = Path("audio")


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/manifest":
            self._serve_manifest()
        else:
            super().do_GET()

    def _serve_manifest(self):
        melodies = []
        if AUDIO_DIR.exists():
            for folder in sorted(AUDIO_DIR.iterdir()):
                if not folder.is_dir():
                    continue
                instruments = sorted(
                    f.stem for f in folder.iterdir() if f.suffix.lower() == ".mp3"
                )
                if not instruments:  # ignorer les dossiers sans MP3
                    continue
                # Nom d'affichage : fichier name.txt prioritaire, sinon transformation du slug
                name_file = folder / "name.txt"
                name = (
                    name_file.read_text(encoding="utf-8").strip()
                    if name_file.exists()
                    else _slug_to_name(folder.name)
                )
                melodies.append({
                    "id": folder.name,
                    "name": name,
                    "instruments": instruments,
                })

        body = json.dumps({"melodies": melodies}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        # Filtrer le bruit des assets statiques courants
        msg = args[0] if args else ""
        if not any(ext in msg for ext in (".css", ".js", ".ico", ".png", ".woff")):
            super().log_message(fmt, *args)


def _slug_to_name(slug: str) -> str:
    """Transforme 'liberee-delivree' → 'Liberee Delivree' (best-effort sans accents)."""
    return slug.replace("-", " ").title()


if __name__ == "__main__":
    os.chdir(Path(__file__).parent)
    httpd = HTTPServer(("", PORT), Handler)
    print(f"🎵  Simulateur Musical  →  http://localhost:{PORT}")
    print("    Ctrl+C pour arrêter\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServeur arrêté.")