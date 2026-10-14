// ============================================================
// Simulateur Boîtier Musical — app.js
// ============================================================

// Correspondance nom d'instrument → emoji affiché sur la carte
const ICONS = {
  piano:      '🎹',
  batterie:   '🥁',
  guitare:    '🎸',
  violon:     '🎻',
  flute:      '🪈',
  trompette:  '🎺',
  voix:       '🎤',
  basse:      '🎸',
  harpe:      '🪕',
  saxophone:  '🎷',
  clarinette: '🎷',
  orgue:      '🎹',
};
const DEFAULT_ICON = '🎵';

// ── État global ──────────────────────────────────────────────
const state = {
  melodies:          [],   // [{ id, name, instruments[] }]
  currentIndex:      0,    // index de la mélodie affichée

  audioCtx:          null, // AudioContext (initialisé au premier clic)
  masterGain:        null, // GainNode maître

  activeTracks:      {},   // { [instrument]: { source: AudioBufferSourceNode } }
  loadingSet:        new Set(), // instruments en cours de chargement
  bufferCache:       {},   // { 'melodie-id/instrument': AudioBuffer }

  // Horloge de lecture (pour la synchro)
  // Position courante = playbackOffset + (audioCtx.currentTime − playbackBaseTime)
  playbackOffset:    0,    // secondes accumulées avant la dernière "pause"
  playbackBaseTime:  null, // audioCtx.currentTime au moment du dernier "play"
};

// ── Références DOM ───────────────────────────────────────────
let $melodyName, $melodyIndex, $btnPrev, $btnNext,
    $grid, $noMelody, $volume, $clock, $btnStop, $toast;

// ============================================================
// Initialisation
// ============================================================
async function init() {
  $melodyName  = document.getElementById('melody-name');
  $melodyIndex = document.getElementById('melody-index');
  $btnPrev     = document.getElementById('btn-prev');
  $btnNext     = document.getElementById('btn-next');
  $grid        = document.getElementById('instruments-grid');
  $noMelody    = document.getElementById('no-melody');
  $volume      = document.getElementById('volume');
  $clock       = document.getElementById('clock');
  $btnStop     = document.getElementById('btn-stop');

  // Créer l'élément toast
  $toast = document.createElement('div');
  $toast.id = 'toast';
  document.body.appendChild($toast);

  // Événements
  $btnPrev.addEventListener('click', () => changeMelody(-1));
  $btnNext.addEventListener('click', () => changeMelody(+1));
  $btnStop.addEventListener('click', stopAll);
  $volume.addEventListener('input', () => {
    if (state.masterGain) state.masterGain.gain.value = parseFloat($volume.value);
  });

  // Charger le manifest depuis le serveur
  try {
    await loadManifest();
  } catch (e) {
    $melodyName.textContent = 'Erreur de chargement';
    showToast('Impossible de charger le manifest. Le serveur est-il lancé ?');
    console.error(e);
    return;
  }

  if (state.melodies.length === 0) {
    $melodyName.textContent = 'Aucune mélodie';
    $noMelody.classList.remove('hidden');
    $btnPrev.disabled = true;
    $btnNext.disabled = true;
    return;
  }

  renderMelody();
  setInterval(updateClock, 200);
}

// ============================================================
// Manifest
// ============================================================
async function loadManifest() {
  const res = await fetch('/api/manifest');
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  state.melodies = data.melodies || [];
}

// ============================================================
// Rendu UI
// ============================================================
function renderMelody() {
  const melody = state.melodies[state.currentIndex];
  $melodyName.textContent  = melody.name;
  $melodyIndex.textContent = `${state.currentIndex + 1} / ${state.melodies.length}`;
  $btnPrev.disabled = state.currentIndex === 0;
  $btnNext.disabled = state.currentIndex === state.melodies.length - 1;
  renderInstruments(melody);
}

function renderInstruments(melody) {
  $grid.innerHTML = '';

  // Instruments disponibles pour cette mélodie
  const available = new Set(melody.instruments);

  // Union de tous les instruments connus (pour afficher les indisponibles en grisé)
  const allKnown = new Set();
  state.melodies.forEach(m => m.instruments.forEach(i => allKnown.add(i)));

  // Ordre d'affichage : disponibles d'abord, puis les grisés
  const order = [
    ...melody.instruments,
    ...[...allKnown].filter(i => !available.has(i)).sort(),
  ];

  order.forEach(name => {
    const isAvailable = available.has(name);
    const isActive    = !!state.activeTracks[name];
    const isLoading   = state.loadingSet.has(name);

    const card = document.createElement('div');
    card.className = 'instrument-card';
    card.dataset.instrument = name;
    if (!isAvailable) card.classList.add('disabled');
    if (isActive)     card.classList.add('active');
    if (isLoading)    card.classList.add('loading');

    card.innerHTML = `
      <span class="card-icon">${ICONS[name] ?? DEFAULT_ICON}</span>
      <span class="card-name">${name}</span>
    `;

    if (isAvailable) {
      card.addEventListener('click', () => toggleInstrument(name));
    }

    $grid.appendChild(card);
  });
}

// ============================================================
// Navigation entre mélodies
// ============================================================
async function changeMelody(delta) {
  const next = state.currentIndex + delta;
  if (next < 0 || next >= state.melodies.length) return;

  // Mémoriser les instruments actuellement posés sur le plateau
  const previouslyActive = Object.keys(state.activeTracks);

  // Arrêter les pistes sans remettre le timer à zéro (on va relancer)
  Object.keys(state.activeTracks).forEach(stopTrack);
  state.playbackBaseTime = null;
  state.playbackOffset   = 0;

  state.currentIndex = next;
  renderMelody();

  // Relancer automatiquement les instruments qui existent dans la nouvelle mélodie
  const newMelody = state.melodies[state.currentIndex];
  const available = new Set(newMelody.instruments);
  const toRestart = previouslyActive.filter(name => available.has(name));

  if (toRestart.length === 0) {
    // Aucun instrument à relancer : mettre à jour l'affichage du timer
    $clock.textContent = '0:00';
    $clock.classList.remove('playing');
    return;
  }

  // Lancer tous les instruments en parallèle
  await Promise.all(toRestart.map(async name => {
    state.loadingSet.add(name);
    setCardLoading(name, true);
    try {
      await startTrack(name);
    } catch (e) {
      console.error(`Erreur chargement "${name}" :`, e);
      showToast(`Impossible de charger "${name}.mp3"`);
    }
    state.loadingSet.delete(name);
    setCardLoading(name, false);
    updateCardState(name);
  }));
}

// ============================================================
// Gestion des pistes audio
// ============================================================
async function toggleInstrument(name) {
  // Ignorer si un chargement est déjà en cours pour cet instrument
  if (state.loadingSet.has(name)) return;

  if (state.activeTracks[name]) {
    // Retirer la figurine du plateau
    stopTrack(name);
    updateCardState(name);

    // Si plus aucune piste active → figer le timer sans le remettre à zéro
    if (Object.keys(state.activeTracks).length === 0) {
      state.playbackOffset += state.audioCtx.currentTime - state.playbackBaseTime;
      state.playbackBaseTime = null;
    }
  } else {
    // Poser la figurine sur le plateau
    state.loadingSet.add(name);
    setCardLoading(name, true);

    try {
      await startTrack(name);
    } catch (e) {
      console.error(`Erreur chargement "${name}" :`, e);
      showToast(`Impossible de charger "${name}.mp3"`);
    }

    state.loadingSet.delete(name);
    setCardLoading(name, false);
    updateCardState(name);
  }
}

async function startTrack(name) {
  const ctx    = getAudioContext();
  const melody = state.melodies[state.currentIndex];
  const sentinelId = melody.id; // pour détecter un changement de mélodie pendant le fetch

  // ── Charger le buffer audio (avec cache) ──
  const cacheKey = `${melody.id}/${name}`;
  if (!state.bufferCache[cacheKey]) {
    const url = `/audio/${melody.id}/${name}.mp3`;
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status} — ${url}`);
    const raw = await res.arrayBuffer();
    state.bufferCache[cacheKey] = await ctx.decodeAudioData(raw);
  }

  // Si la mélodie a changé pendant le chargement async, on abandonne silencieusement
  if (state.melodies[state.currentIndex].id !== sentinelId) return;

  const buffer = state.bufferCache[cacheKey];

  // ── Calculer l'offset de synchronisation ──
  // currentPosition = secondes depuis le début de la "session" de lecture
  let currentPosition;
  if (state.playbackBaseTime !== null) {
    currentPosition = state.playbackOffset + (ctx.currentTime - state.playbackBaseTime);
  } else {
    currentPosition = state.playbackOffset; // timer figé depuis la dernière pause
    state.playbackBaseTime = ctx.currentTime; // reprendre le comptage
  }

  const startOffset = currentPosition % buffer.duration;

  // ── Créer le nœud audio et démarrer ──
  const source = ctx.createBufferSource();
  source.buffer = buffer;
  source.loop   = true;
  source.connect(state.masterGain);
  source.start(0, startOffset);

  state.activeTracks[name] = { source };
}

function stopTrack(name) {
  const track = state.activeTracks[name];
  if (!track) return;
  try { track.source.stop(); }      catch (_) {}
  try { track.source.disconnect(); } catch (_) {}
  delete state.activeTracks[name];
}

function stopAll() {
  Object.keys(state.activeTracks).forEach(stopTrack);
  // Réinitialiser complètement la session de lecture
  state.playbackBaseTime = null;
  state.playbackOffset   = 0;
  // Mettre à jour les cartes
  $grid.querySelectorAll('.instrument-card.active').forEach(c => c.classList.remove('active'));
  $clock.textContent = '0:00';
  $clock.classList.remove('playing');
}

// ============================================================
// AudioContext (initialisé au premier geste utilisateur)
// ============================================================
function getAudioContext() {
  if (!state.audioCtx) {
    state.audioCtx  = new AudioContext();
    state.masterGain = state.audioCtx.createGain();
    state.masterGain.gain.value = parseFloat($volume.value);
    state.masterGain.connect(state.audioCtx.destination);
  }
  // Reprendre si suspendu (politique autoplay du navigateur)
  if (state.audioCtx.state === 'suspended') state.audioCtx.resume();
  return state.audioCtx;
}

// ============================================================
// Horloge de lecture
// ============================================================
function updateClock() {
  const hasActive = Object.keys(state.activeTracks).length > 0;

  if (!state.audioCtx || state.playbackBaseTime === null) {
    // Aucune piste en cours : afficher l'offset figé ou 0:00
    $clock.classList.remove('playing');
    $clock.textContent = formatTime(state.playbackOffset);
    return;
  }

  const elapsed = state.playbackOffset + (state.audioCtx.currentTime - state.playbackBaseTime);
  $clock.textContent = formatTime(elapsed);
  $clock.classList.toggle('playing', hasActive);
}

function formatTime(seconds) {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60).toString().padStart(2, '0');
  return `${m}:${s}`;
}

// ============================================================
// Helpers UI
// ============================================================
function updateCardState(name) {
  const card = $grid.querySelector(`[data-instrument="${CSS.escape(name)}"]`);
  if (!card) return;
  card.classList.toggle('active', !!state.activeTracks[name]);
}

function setCardLoading(name, loading) {
  const card = $grid.querySelector(`[data-instrument="${CSS.escape(name)}"]`);
  if (!card) return;
  card.classList.toggle('loading', loading);
}

let _toastTimer = null;
function showToast(msg) {
  $toast.textContent = msg;
  $toast.classList.add('visible');
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => $toast.classList.remove('visible'), 3500);
}

// ============================================================
// Démarrage
// ============================================================
document.addEventListener('DOMContentLoaded', init);