# Simulateur Boîtier Musical

Simulateur PC pour tester le comportement d'un boîtier musical connecté pour enfants.
Cliquer sur une figurine pose l'instrument sur le plateau et lance sa piste audio, synchronisée avec les autres pistes actives.

## Lancer l'application

```bash
python server.py
```

Ouvrir ensuite : **http://localhost:8000**

> Le serveur sert les fichiers statiques **et** scanne `/audio` à la volée pour détecter les mélodies et instruments disponibles.

---

## Ajouter une mélodie

1. Créer un dossier dans `/audio` avec un nom en kebab-case :
   ```
   audio/ma-nouvelle-melodie/
   ```
2. Y placer les pistes MP3, une par instrument :
   ```
   audio/ma-nouvelle-melodie/piano.mp3
   audio/ma-nouvelle-melodie/guitare.mp3
   ```
3. **Optionnel** — pour un nom d'affichage avec accents, créer un fichier `name.txt` dans le dossier :
   ```
   audio/ma-nouvelle-melodie/name.txt   ← contient "Ma Nouvelle Mélodie"
   ```
   Sans ce fichier, le nom est dérivé du slug (`ma-nouvelle-melodie` → `Ma Nouvelle Melodie`).

4. Recharger la page — la mélodie apparaît automatiquement.

---

## Ajouter un instrument

Ajouter un fichier `<instrument>.mp3` dans le(s) dossier(s) mélodie concernés.
Le nom du fichier (sans extension, en minuscule sans accent) est utilisé comme identifiant.

Instruments reconnus avec emoji dédié : `piano`, `batterie`, `guitare`, `violon`, `flute`, `trompette`, `voix`, `basse`, `harpe`, `saxophone`, `clarinette`, `orgue`.
Tout autre nom affiche 🎵 par défaut.

---

## Comportement de la synchronisation

- **Poser une figurine** → démarre la piste à la position courante (synchronisée avec les autres).
- **Retirer une figurine** → stoppe uniquement cette piste ; les autres continuent.
- **Retirer toutes les figurines** → le timer se fige (pas de remise à zéro).
- **Reposer une figurine** → repart de la position figée (les pistes restent calées).
- **Bouton Stop** ou **changement de mélodie** → tout s'arrête et le timer revient à 0:00.

---

## Architecture

```
simu_boitier_pc/
├── server.py        # Serveur HTTP : fichiers statiques + GET /api/manifest
├── index.html       # Structure de la page
├── style.css        # Mise en forme
├── app.js           # Logique : manifest, Web Audio API, synchro des pistes
└── audio/
    └── <melodie>/
        ├── name.txt          # (optionnel) Nom d'affichage
        ├── piano.mp3
        ├── guitare.mp3
        └── ...
```