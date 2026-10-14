# Boîtier Musical RFID

Simulateur du boîtier Mélio, piloté par le **boîtier ESP32 + 5 lecteurs PN532**.
On pose une figurine équipée d'un tag RFID sur l'un des lecteurs → l'instrument
correspondant se lance automatiquement. On retire la figurine → l'instrument
s'arrête. Le changement de mélodie reste manuel (boutons ◀ ▶).

> L'application de base (`../`) n'est pas modifiée. Cette version réutilise
> ses fichiers audio (`../audio`) sans les dupliquer.

## Principe

```
Tags RFID ──► 5 lecteurs PN532 ──► ESP32 ──USB──► esp32_source.py ──► server.py (/api/tags) ──► navigateur (Web Audio)
un tag =      via multiplexeur    événements      suivi des tags     polling 200 ms              lecture synchronisée
un instrument TCA9548A (I2C)      JSON 115200 bd  posés
```

- **Côté ESP32** : programme `melio_5_lecteurs_v4.ino`. Il interroge les 5 lecteurs
  chacun leur tour et envoie un événement JSON par tag posé ou retiré :
  `{"reader":2,"event":"on","uid":"53:C0:FE:05:63:00:01"}`
- `esp32_source.py` : écoute l'ESP32, suit les tags présents et leur lecteur,
  mode apprentissage.
- `server.py` : serveur web + pont `/api/tags` (la source RFID tourne dans un thread de fond).
- `index.html` / `app.js` / `style.css` : interface (cartes pilotées par le RFID, non cliquables).
- `tags.json` : association `UID → instrument`.
- `reader.py` / `st25r200.py` : ancienne source (kit ST25R200), conservée en
  secours. **Ne pas supprimer** : `reader.py` fournit aussi la lecture/écriture
  de `tags.json`.

## Prérequis

- Python 3.8+
- La bibliothèque **pyserial** :

```bash
pip install pyserial
```

- Le boîtier ESP32 câblé (multiplexeur + 5 lecteurs PN532 en mode I2C) avec
  le programme `melio_5_lecteurs_v4.ino` téléversé.
- **Fermer le moniteur série de l'IDE Arduino** avant de lancer les scripts :
  il garde le port COM ouvert, ce qui empêche Python d'y accéder.

Le port de l'ESP32 est détecté automatiquement (puces USB CP210x, CH340, CH9102).
Au besoin, forcez-le avec `--port COM5`.

## 1) Vérifier la communication avec le boîtier

```bash
python esp32_source.py            # ou : python esp32_source.py --port COM5
```

Affiche en continu l'état de la connexion, les tags posés avec le numéro de
leur lecteur, et les instruments correspondants. Ajoutez `--debug` pour voir
les lignes brutes envoyées par l'ESP32 (utile pour diagnostiquer).

## 2) Associer chaque tag à un instrument (mode apprentissage)

```bash
python esp32_source.py --learn
```

Posez **une figurine à la fois** sur n'importe quel lecteur : le script lit
l'UID et demande à quel instrument l'associer. Tapez par ex. `piano`,
`batterie`, `guitare`, `violon`, `flute`, `trompette`… (le nom doit
correspondre au fichier `<instrument>.mp3` des mélodies). Le mapping est
enregistré dans `tags.json`.

Exemple de `tags.json` obtenu :

```json
{
  "instruments": {
    "53C0FE05630001": "piano",
    "5379F905630001": "batterie"
  }
}
```

> Astuce : pour ré-attribuer un tag, relancez `--learn` et reposez la figurine.
> Le serveur recharge `tags.json` automatiquement, inutile de le redémarrer.

## 3) Lancer le boîtier

```bash
python server.py
```

Puis ouvrez **http://localhost:8001**.

Posez des figurines sur les lecteurs : les instruments correspondants jouent,
synchronisés. Plusieurs figurines en même temps = plusieurs instruments. La
pastille en haut à droite indique l'état de la liaison avec l'ESP32 (vert =
connecté, rouge = déconnecté).

### Options utiles

```bash
python server.py --port COM5        # forcer le port série de l'ESP32
python server.py --debug            # afficher les lignes reçues de l'ESP32
python server.py --no-rfid          # web seul, sans boîtier (test interface)
python server.py --http-port 8080   # changer le port web
python server.py --source st25r200  # revenir à l'ancien kit ST25R200 (voir annexe)
```

## Boutons de volume (firmware v4)

Deux boutons Heschen HS-16 (momentanés) sont reliés à l'ESP32 :

| Bouton | Borne **NO** | Borne **C** |
|---|---|---|
| Bouton 1 : volume − | ESP32 **D26** | rail **GND** |
| Bouton 2 : volume + | ESP32 **D25** | rail **GND** |

Les deux autres bornes (voyant 220 V) restent **non branchées**.

Chaque appui envoie `{"event":"volume","dir":"down"}` ou `{"event":"volume","dir":"up"}`.
Un bouton maintenu répète l'action toutes les 200 ms. L'interface applique
**−5 % / +5 %** au curseur de volume et affiche une notification.

## Tags compatibles

Les lecteurs PN532 lisent les tags **NFC-A / ISO14443A** : NTAG213/215/216,
Mifare Ultralight, ST25TN… (UID de 4, 7 ou 10 octets).

> ⚠️ Les tags **NFC-V / ISO15693** (ex. ST25TV, UID commençant par `E0…`) ne
> sont **pas** lus par le PN532. Ils ne fonctionnaient qu'avec l'ancien kit ST25R200.

L'UID affiché par le mode apprentissage est exactement la clé utilisée dans
`tags.json` (sans les `:` envoyés par l'ESP32).

## Dépannage

| Symptôme | Cause probable / solution |
|---|---|
| « ESP32 introuvable » | Carte non branchée, câble USB « charge uniquement », ou pilote USB manquant. Sinon `--port COM5`. |
| Erreur d'accès au port / port occupé | Le moniteur série de l'IDE Arduino (ou un autre programme) est ouvert : fermez-le. |
| Pastille rouge « Lecteur déconnecté » | Le serveur tourne mais l'ESP32 n'est pas joignable ; il retente tout seul toutes les 2 s. |
| Un lecteur ne détecte rien | Vérifier dans le moniteur série de l'IDE que les 5 lecteurs sont « OK » au démarrage de l'ESP32 (sinon : câblage, mode I2C du lecteur). |
| Un tag n'allume rien | UID absent de `tags.json`, ou instrument absent de la mélodie courante. Relancez `--learn`. |
| Voile « Appuyez pour activer le son » | Normal au chargement : les navigateurs interdisent l'audio tant qu'on n'a pas interagi avec la page. Un appui n'importe où le fait disparaître et débloque le son. |
| Figurine détectée (carte allumée) mais aucun son | L'audio n'a pas été débloqué : appuie une fois dans la page. Si l'horloge reste figée à 0:00 alors qu'une carte est active, c'est ce cas. |
| Les boutons de volume ne font rien | Vérifier dans le moniteur série de l'IDE que chaque appui affiche `{"event":"volume",...}`. Sinon : câblage (borne NO sur D25/D26, borne C sur GND). |

## Notes techniques

- La liaison série est ouverte **sans activer les lignes DTR/RTS**, pour ne pas
  provoquer de reset ni bloquer l'ESP32 en mode téléchargement.
- Quand l'ESP32 redémarre (ligne `# === Melio…`), la liste des tags présents
  est remise à zéro.
- `/api/tags` renvoie aussi `positions` : `{ UID: numéro du lecteur }`. Non
  utilisé par l'interface pour l'instant, prévu pour des comportements liés à
  la zone du plateau.
- Pour ajuster la réactivité côté ESP32, voir `MISSES_BEFORE_REMOVED` et
  `READ_TIMEOUT_MS` en haut de `melio_5_lecteurs_v4.ino`.

---

## Annexe : ancienne source, kit ST25R200 (STEVAL-25R200SA)

Conservée en secours. Lancement : `python server.py --source st25r200`.

- Fermer le logiciel « ST25R200 Eval GUI » avant (il occupe le port COM).
- Port par défaut du kit : COM4 à 921600 bauds (détection automatique).
- Test de communication : `python st25r200.py` (ou `python st25r200.py COM4`).
- Mode apprentissage avec ce kit : `python reader.py --learn`.
- Ce kit lit à la fois les tags NFC-A (ISO14443A) et NFC-V (ISO15693).

Protocole implémenté d'après `ST25R_Protocol_Description.html` (livré avec le
GUI). Séquence d'un cycle d'inventaire : `rfalNfcaPollerInitialize` →
`rfalFieldOnAndStartGT` → `rfalNfcaPollerFullCollisionResolution` →
`rfalFieldOff`, puis l'équivalent NFC-V. Réglages : `dev_limit` et
`compliance_mode` dans `st25r200.py`, `poll_interval` dans `reader.py`.
