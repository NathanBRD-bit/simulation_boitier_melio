// ============================================================
// Boîtier Musical RFID — app.js
// La lecture des instruments est pilotée par les tags RFID :
//   tag présent dans le champ  = instrument joué
//   tag retiré                 = instrument arrêté
// Le changement de mélodie reste manuel (boutons ◀ ▶).
// Les cartes instruments ne sont PAS cliquables.
// ============================================================

const ICONS = {
  piano: '🎹', batterie: '🥁', guitare: '🎸', violon: '🎻',
  flute: '🪈', trompette: '🎺', voix: '🎤', basse: '🎸',
  harpe: '🪕', saxophone: '🎷', clarinette: '🎷', orgue: '🎹',
};
const DEFAULT_ICON = '🎵';
const POLL_MS = 200; // fréquence d'interrogation du lecteur RFID
const VOLUME_STEP = 0.05; // un appui sur un bouton du boîtier = 5 %

const state = {
  melodies: [],
  currentIndex: 0,

  audioCtx: null,
  masterGain: null,

  activeTracks: {},        // { instrument: { source } }
  loadingSet: new Set(),
  bufferCache: {},         // { 'melodie-id/instrument': AudioBuffer }

  playbackOffset: 0,
  playbackBaseTime: null,

  desired: new Set(),      // instruments demandés par le RFID
  readerConnected: false,

  volumeClicks: null,      // dernier compteur reçu des boutons du boîtier
  volumeSession: null,     // identifiant de session du serveur
};

let $melodyName, $melodyIndex, $btnPrev, $btnNext,
    $grid, $noMelody, $volume, $clock, $toast,
    $readerStatus, $readerLabel, $audioLock;

// ============================================================
async function init() {
  $melodyName   = document.getElementById('melody-name');
  $melodyIndex  = document.getElementById('melody-index');
  $btnPrev      = document.getElementById('btn-prev');
  $btnNext      = document.getElementById('btn-next');
  $grid         = document.getElementById('instruments-grid');
  $noMelody     = document.getElementById('no-melody');
  $volume       = document.getElementById('volume');
  $clock        = document.getElementById('clock');
  $readerStatus = document.getElementById('reader-status');
  $readerLabel  = document.getElementById('reader-label');
  $audioLock    = document.getElementById('audio-lock');

  $toast = document.createElement('div');
  $toast.id = 'toast';
  document.body.appendChild($toast);

  $btnPrev.addEventListener('click', () => changeMelody(-1));
  $btnNext.addEventListener('click', () => changeMelody(+1));
  $volume.addEventListener('input', () => setVolume(parseFloat($volume.value), false));

  // L'API Web Audio exige un geste utilisateur pour démarrer le son : sans lui,
  // le contexte reste "suspended" et les pistes jouent dans le vide (figurine
  // détectée, aucun son). On le crée ET on le relance dès le premier geste,
  // même si aucune figurine n'a encore été posée.
  ['pointerdown', 'keydown', 'touchstart'].forEach(evt =>
    document.addEventListener(evt, unlockAudio));
  setInterval(refreshAudioLock, 200);
  refreshAudioLock();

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
  pollRfid();                       // démarre la boucle RFID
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
// Boucle RFID : interroge /api/tags et synchronise la lecture
// ============================================================
async function pollRfid() {
  try {
    const res = await fetch('/api/tags');
    if (res.ok) {
      const data = await res.json();
      setReaderStatus(data.connected, data.error);
      applyVolumeButtons(data);
      state.desired = new Set(data.instruments || []);
      syncTracks();
    }
  } catch (_) {
    setReaderStatus(false, 'serveur injoignable');
  } finally {
    setTimeout(pollRfid, POLL_MS);
  }
}

// ============================================================
// Volume : curseur à l'écran + boutons physiques du boîtier
// ============================================================
function setVolume(value, notify) {
  const v = Math.round(Math.min(1, Math.max(0, value)) * 100) / 100;
  $volume.value = v;
  if (state.masterGain) state.masterGain.gain.value = v;
  if (notify) showToast(`🔊 Volume ${Math.round(v * 100)} %`);
}

// Le serveur envoie un compteur cumulé (+1 par appui "+", -1 par appui "−").
// On applique uniquement la différence depuis la dernière interrogation.
function applyVolumeButtons(data) {
  if (typeof data.volume_clicks !== 'number') return;   // source sans boutons

  if (data.session !== state.volumeSession || state.volumeClicks === null) {
    // premier passage ou serveur redémarré : on se recale sans rien appliquer
    state.volumeSession = data.session;
    state.volumeClicks  = data.volume_clicks;
    return;
  }

  const delta = data.volume_clicks - state.volumeClicks;
  state.volumeClicks = data.volume_clicks;
  if (delta !== 0) setVolume(parseFloat($volume.value) + delta * VOLUME_STEP, true);
}

function setReaderStatus(connected, error) {
  state.readerConnected = connected;
  $readerStatus.classList.toggle('connected', connected);
  $readerStatus.classList.toggle('disconnected', !connected);
  $readerLabel.textContent = connected ? 'Lecteur connecté' : 'Lecteur déconnecté';
  if (!connected && error) $readerStatus.title = error;
}

// Compare l'ensemble "désiré" (RFID) à ce qui joue, pour la mélodie courante.
function syncTracks() {
  const melody = state.melodies[state.currentIndex];
  if (!melody) return;
  const available = new Set(melody.instruments);

  // instruments à démarrer : désirés, dispo dans la mélodie, pas déjà actifs
  for (const name of state.desired) {
    if (available.has(name) && !state.activeTracks[name] && !state.loadingSet.has(name)) {
      startInstrument(name);
    }
  }
  // instruments à arrêter : actifs mais plus désirés
  for (const name of Object.keys(state.activeTracks)) {
    if (!state.desired.has(name)) {
      stopTrack(name);
      updateCardState(name);
    }
  }
  // plus aucune figurine posee -> on remet la lecture a zero (0:00).
  // La prochaine figurine relancera donc depuis le debut du morceau.
  if (Object.keys(state.activeTracks).length === 0) {
    state.playbackOffset  = 0;
    state.playbackBaseTime = null;
  }
}

async function startInstrument(name) {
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
  const available = new Set(melody.instruments);

  const allKnown = new Set();
  state.melodies.forEach(m => m.instruments.forEach(i => allKnown.add(i)));

  const order = [
    ...melody.instruments,
    ...[...allKnown].filter(i => !available.has(i)).sort(),
  ];

  order.forEach(name => {
    const isAvailable = available.has(name);
    const isActive    = !!state.activeTracks[name];
    const isLoading   = state.loadingSet.has(name);

    const card = document.createElement('div');
    card.className = 'instrument-card';   // pas de curseur "cliquable" : piloté par RFID
    card.dataset.instrument = name;
    if (!isAvailable) card.classList.add('disabled');
    if (isActive)     card.classList.add('active');
    if (isLoading)    card.classList.add('loading');

    card.innerHTML = `
      <span class="card-icon">${ICONS[name] ?? DEFAULT_ICON}</span>
      <span class="card-name">${name}</span>
    `;
    // Cartes NON cliquables : la lecture est uniquement pilotée par les tags RFID.
    $grid.appendChild(card);
  });
}

// ============================================================
// Navigation entre mélodies (manuelle)
// ============================================================
async function changeMelody(delta) {
  const next = state.currentIndex + delta;
  if (next < 0 || next >= state.melodies.length) return;

  // instruments actuellement posés (selon le RFID)
  const previouslyActive = Object.keys(state.activeTracks);

  Object.keys(state.activeTracks).forEach(stopTrack);
  state.playbackBaseTime = null;
  state.playbackOffset   = 0;

  state.currentIndex = next;
  renderMelody();

  // relance les instruments toujours posés qui existent dans la nouvelle mélodie
  const newMelody = state.melodies[state.currentIndex];
  const available = new Set(newMelody.instruments);
  const toRestart = previouslyActive.filter(name =>
    available.has(name) && state.desired.has(name));

  if (toRestart.length === 0) {
    $clock.textContent = '0:00';
    $clock.classList.remove('playing');
    return;
  }

  await Promise.all(toRestart.map(name => startInstrument(name)));
}

// ============================================================
// Gestion des pistes audio (synchronisées)
// ============================================================
async function startTrack(name) {
  const ctx    = getAudioContext();
  const melody = state.melodies[state.currentIndex];
  const sentinelId = melody.id;

  const cacheKey = `${melody.id}/${name}`;
  if (!state.bufferCache[cacheKey]) {
    const url = `/audio/${melody.id}/${name}.mp3`;
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status} — ${url}`);
    const raw = await res.arrayBuffer();
    state.bufferCache[cacheKey] = await ctx.decodeAudioData(raw);
  }

  if (state.melodies[state.currentIndex].id !== sentinelId) return;

  // La figurine a pu etre retiree pendant le chargement du MP3 : dans ce cas la
  // piste n'etait pas encore dans activeTracks, donc syncTracks() n'a rien pu
  // arreter. Sans ce garde-fou, l'instrument demarre alors que le tag est parti.
  if (!state.desired.has(name)) return;

  // Jamais deux sources pour le meme instrument : si une piste joue deja, la
  // remplacer sans l'arreter la laisserait tourner sans reference (plus moyen
  // de l'arreter) -> on entend l'instrument en double, avec un decalage.
  stopTrack(name);

  const buffer = state.bufferCache[cacheKey];

  let currentPosition;
  if (state.playbackBaseTime !== null) {
    currentPosition = state.playbackOffset + (ctx.currentTime - state.playbackBaseTime);
  } else {
    currentPosition = state.playbackOffset;
    state.playbackBaseTime = ctx.currentTime;
  }
  const startOffset = currentPosition % buffer.duration;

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
  try { track.source.stop(); }       catch (_) {}
  try { track.source.disconnect(); } catch (_) {}
  delete state.activeTracks[name];
}

// ============================================================
// Déverrouillage audio (politique d'autoplay du navigateur)
// ============================================================
function audioUnlocked() {
  return !!state.audioCtx && state.audioCtx.state === 'running';
}

function unlockAudio() {
  // getAudioContext() crée le contexte puis appelle resume() : appelé depuis un
  // vrai geste utilisateur, c'est ce qui autorise réellement la lecture.
  getAudioContext().resume().then(refreshAudioLock).catch(() => {});
  refreshAudioLock();
}

// Affiche le voile tant que l'audio est bloqué : plus de panne silencieuse.
function refreshAudioLock() {
  if ($audioLock) $audioLock.classList.toggle('hidden', audioUnlocked());
}

// ============================================================
// AudioContext
// ============================================================
function getAudioContext() {
  if (!state.audioCtx) {
    state.audioCtx   = new AudioContext();
    state.masterGain = state.audioCtx.createGain();
    state.masterGain.gain.value = parseFloat($volume.value);
    state.masterGain.connect(state.audioCtx.destination);
  }
  if (state.audioCtx.state === 'suspended') state.audioCtx.resume();
  return state.audioCtx;
}

// ============================================================
// Horloge
// ============================================================
function updateClock() {
  const hasActive = Object.keys(state.activeTracks).length > 0;
  if (!state.audioCtx || state.playbackBaseTime === null) {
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

document.addEventListener('DOMContentLoaded', init);
