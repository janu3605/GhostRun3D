/* ═══════════════════════════════════════════════════════════════
   GhostRun 3D — Canvas Renderer (main.js)

   Orchestrates MapLibre GL JS (3D terrain) + deck.gl (TripsLayer)
   to animate a race between an actual runner and a pace ghost.

   Data flow:
     sample-race.json → loadRaceData() → buildTripSegments()
       → deck.MapboxOverlay → animation loop → HUD updates

   This page is the rendering surface that Puppeteer captures
   frame-by-frame in Phase 4.
   ═══════════════════════════════════════════════════════════════ */

// ── Configuration ──────────────────────────────────────────────────

const CONFIG = {
  // ** IMPORTANT: Replace with your MapTiler API key **
  // Get one (free, no credit card) at https://cloud.maptiler.com/account/keys/
  MAPTILER_KEY: window.__MAPTILER_KEY__ || '46Gb0gsD2goY285kBCh7',

  // Map style (MapTiler light theme with road labels)
  MAP_STYLE_TEMPLATE: 'https://api.maptiler.com/maps/streets-v2/style.json?key=',

  // Terrain
  TERRAIN_EXAGGERATION: 1.5,

  // Camera
  INITIAL_PITCH: 68,
  INITIAL_ZOOM: 15.5,
  CAMERA_LERP_SPEED: 0.04,     // how fast camera catches up (0–1)
  CAMERA_BEARING_LERP: 0.025,  // bearing smoothing (slower = smoother)
  LOOK_AHEAD_SECONDS: 8,       // camera looks N seconds ahead of runner

  // Animation
  TARGET_VIDEO_DURATION_S: 75,  // how long the output video should be
  TRAIL_LENGTH_RATIO: 0.06,    // trail length as fraction of race duration

  // Visual
  RUNNER_WIDTH_CORE: 5,
  RUNNER_WIDTH_GLOW: 16,
  GHOST_WIDTH_CORE: 3,
  GHOST_WIDTH_GLOW: 14,
  GHOST_COLOR: [100, 190, 255],
  GHOST_CORE_ALPHA: 160,
  GHOST_GLOW_ALPHA: 35,
  SEGMENT_SIZE: 6,  // GPS points per HR-color segment

  // Data URL (fallback)
  SAMPLE_DATA_URL: 'data/sample-race.json',
};


// ── Heart Rate → Color Scale ───────────────────────────────────────

/**
 * Map a heart rate value to an RGBA color using a physiological
 * zone-based gradient.  Produces a smooth cinema-grade heat map.
 *
 * Zones (approximately):
 *   < 110  →  cool blue    (Zone 1: recovery)
 *   120    →  cyan          (Zone 2: easy aerobic)
 *   140    →  green         (Zone 3: tempo)
 *   155    →  yellow        (Zone 3-4: threshold)
 *   170    →  orange        (Zone 4: VO2max)
 *   185    →  red           (Zone 5: anaerobic)
 *   > 190  →  hot magenta   (Zone 5+: max effort)
 */
const HR_STOPS = [
  { hr: 100, color: [20,  80,  255] },
  { hr: 120, color: [0,   200, 220] },
  { hr: 140, color: [0,   230, 100] },
  { hr: 155, color: [255, 240, 0]   },
  { hr: 170, color: [255, 130, 0]   },
  { hr: 185, color: [255, 40,  40]  },
  { hr: 195, color: [255, 20,  180] },
];

function hrToColor(hr, alpha = 255) {
  if (hr == null) return [0, 200, 255, alpha];

  // Clamp to stop range
  if (hr <= HR_STOPS[0].hr) return [...HR_STOPS[0].color, alpha];
  if (hr >= HR_STOPS[HR_STOPS.length - 1].hr) {
    return [...HR_STOPS[HR_STOPS.length - 1].color, alpha];
  }

  // Find bracketing stops and interpolate
  for (let i = 0; i < HR_STOPS.length - 1; i++) {
    const lo = HR_STOPS[i];
    const hi = HR_STOPS[i + 1];
    if (hr >= lo.hr && hr <= hi.hr) {
      const t = (hr - lo.hr) / (hi.hr - lo.hr);
      return [
        Math.round(lo.color[0] + (hi.color[0] - lo.color[0]) * t),
        Math.round(lo.color[1] + (hi.color[1] - lo.color[1]) * t),
        Math.round(lo.color[2] + (hi.color[2] - lo.color[2]) * t),
        alpha,
      ];
    }
  }
  return [0, 200, 255, alpha];
}

/** Lighten a color toward white for glow layers. */
function glowColor(baseColor, glowAlpha = 40) {
  return [
    Math.min(255, baseColor[0] + 60),
    Math.min(255, baseColor[1] + 60),
    Math.min(255, baseColor[2] + 60),
    glowAlpha,
  ];
}


// ── Utility Functions ──────────────────────────────────────────────

function lerp(a, b, t) {
  return a + (b - a) * t;
}

/** Lerp angles handling the 360° wraparound. */
function lerpAngle(a, b, t) {
  let diff = b - a;
  if (diff > 180) diff -= 360;
  if (diff < -180) diff += 360;
  return a + diff * t;
}

/** Compute bearing (degrees, 0=North) between two [lng, lat] points. */
function computeBearing(p1, p2) {
  const dLng = (p2[0] - p1[0]) * Math.PI / 180;
  const lat1 = p1[1] * Math.PI / 180;
  const lat2 = p2[1] * Math.PI / 180;
  const y = Math.sin(dLng) * Math.cos(lat2);
  const x = Math.cos(lat1) * Math.sin(lat2) -
            Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLng);
  return (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;
}

/** Format seconds to MM:SS string. */
function formatTime(totalSeconds) {
  const m = Math.floor(totalSeconds / 60);
  const s = Math.floor(totalSeconds % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

/**
 * Binary-search interpolation: given parallel arrays of
 * coords and timestamps, return the [lng, lat] at time t.
 */
function interpolatePosition(path, timestamps, t) {
  if (t <= timestamps[0]) return path[0];
  if (t >= timestamps[timestamps.length - 1]) return path[path.length - 1];

  // Binary search for the bracketing interval
  let lo = 0, hi = timestamps.length - 1;
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1;
    if (timestamps[mid] <= t) lo = mid;
    else hi = mid;
  }

  const frac = (t - timestamps[lo]) / (timestamps[hi] - timestamps[lo]);
  return [
    lerp(path[lo][0], path[hi][0], frac),
    lerp(path[lo][1], path[hi][1], frac),
  ];
}

/** Interpolate a value from a parallel array at time t. */
function interpolateValue(values, timestamps, t) {
  if (t <= timestamps[0]) return values[0];
  if (t >= timestamps[timestamps.length - 1]) return values[values.length - 1];

  let lo = 0, hi = timestamps.length - 1;
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1;
    if (timestamps[mid] <= t) lo = mid;
    else hi = mid;
  }

  const frac = (t - timestamps[lo]) / (timestamps[hi] - timestamps[lo]);
  if (values[lo] == null || values[hi] == null) return values[lo] ?? values[hi];
  return Math.round(lerp(values[lo], values[hi], frac));
}


// ── Data Loading ───────────────────────────────────────────────────

async function loadRaceData() {
  // Priority 1: injected by Puppeteer for video recording
  if (window.__RACE_DATA__) {
    console.log('[GhostRun] Using injected race data');
    return window.__RACE_DATA__;
  }

  const params = new URLSearchParams(window.location.search);
  const activityId = params.get('activity_id');
  const athleteId = params.get('athlete_id');
  const pace = params.get('pace') || '6:00 /km';

  // Priority 2: Real Strava Data from Picker
  if (activityId && athleteId) {
    console.log(`[GhostRun] Fetching real Strava activity: ${activityId}`);
    
    // 1. Fetch cleaned streams
    const streamResp = await fetch(`/activities/${activityId}/streams?athlete_id=${athleteId}`);
    if (!streamResp.ok) {
      throw new Error(`Failed to load Strava streams: ${streamResp.status}`);
    }
    const streams = await streamResp.json();

    // 2. Compile TripLayer payload using GhostEngine math
    console.log(`[GhostRun] Compiling 3D race payload (Pace: ${pace})`);
    const payloadResp = await fetch(`/race/payload`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ streams, target_pace: pace })
    });
    
    if (!payloadResp.ok) {
      throw new Error(`Failed to compile race payload: ${payloadResp.status}`);
    }
    
    return payloadResp.json();
  }

  // Priority 3: Sample data file
  const dataUrl = params.get('data_url') || CONFIG.SAMPLE_DATA_URL;
  console.log(`[GhostRun] Fetching fallback sample data from: ${dataUrl}`);
  const resp = await fetch(dataUrl);
  if (!resp.ok) throw new Error(`Failed to load race data: ${resp.status}`);
  return resp.json();
}


// ── Trip Segment Builder ───────────────────────────────────────────

/**
 * Split the runner's path into overlapping segments, each coloured
 * by the average heart rate within that segment.
 *
 * Each segment becomes a separate "trip" in the TripsLayer data array
 * so it gets its own per-object color.
 */
function buildRunnerSegments(path, timestamps, heartrates) {
  const segments = [];
  const segSize = CONFIG.SEGMENT_SIZE;

  for (let i = 0; i < path.length - 1; i += segSize - 1) {
    const end = Math.min(i + segSize, path.length);
    const segPath = path.slice(i, end);
    const segTimes = timestamps.slice(i, end);
    const segHR = heartrates.slice(i, end);

    // Average HR for this segment (skip nulls)
    const validHR = segHR.filter(h => h != null);
    const avgHR = validHR.length > 0
      ? validHR.reduce((a, b) => a + b, 0) / validHR.length
      : null;

    segments.push({
      path: segPath,
      timestamps: segTimes,
      color: hrToColor(avgHR, 255),
      glowColor: glowColor(hrToColor(avgHR), CONFIG.GHOST_GLOW_ALPHA + 15),
    });
  }

  return segments;
}

/** Build a single-trip array for the ghost entity. */
function buildGhostTrip(path, timestamps) {
  return [{
    path,
    timestamps,
    color: [...CONFIG.GHOST_COLOR, CONFIG.GHOST_CORE_ALPHA],
    glowColor: [...CONFIG.GHOST_COLOR, CONFIG.GHOST_GLOW_ALPHA],
  }];
}


// ── Layer Factory ──────────────────────────────────────────────────

function createLayers(runnerSegments, ghostTrips, currentTime, trailLength) {
  return [
    // ── Ghost outer glow ──────────────────────────────────
    new deck.TripsLayer({
      id: 'ghost-glow',
      data: ghostTrips,
      getPath: d => d.path,
      getTimestamps: d => d.timestamps,
      getColor: d => d.glowColor,
      currentTime,
      trailLength,
      widthMinPixels: CONFIG.GHOST_WIDTH_GLOW,
      jointRounded: true,
      capRounded: true,
      opacity: 1,
    }),

    // ── Ghost core trail ──────────────────────────────────
    new deck.TripsLayer({
      id: 'ghost-core',
      data: ghostTrips,
      getPath: d => d.path,
      getTimestamps: d => d.timestamps,
      getColor: d => d.color,
      currentTime,
      trailLength,
      widthMinPixels: CONFIG.GHOST_WIDTH_CORE,
      jointRounded: true,
      capRounded: true,
      opacity: 1,
    }),

    // ── Runner outer glow ─────────────────────────────────
    new deck.TripsLayer({
      id: 'runner-glow',
      data: runnerSegments,
      getPath: d => d.path,
      getTimestamps: d => d.timestamps,
      getColor: d => d.glowColor,
      currentTime,
      trailLength,
      widthMinPixels: CONFIG.RUNNER_WIDTH_GLOW,
      jointRounded: true,
      capRounded: true,
      opacity: 1,
    }),

    // ── Runner core trail ─────────────────────────────────
    new deck.TripsLayer({
      id: 'runner-core',
      data: runnerSegments,
      getPath: d => d.path,
      getTimestamps: d => d.timestamps,
      getColor: d => d.color,
      currentTime,
      trailLength,
      widthMinPixels: CONFIG.RUNNER_WIDTH_CORE,
      jointRounded: true,
      capRounded: true,
      opacity: 1,
    }),
  ];
}


// ── Camera Controller ──────────────────────────────────────────────

class CinematicCamera {
  constructor(map, raceData) {
    this.map = map;
    this.path = raceData.path;
    this.runnerTs = raceData.runner_timestamps;
    this.ghostTs = raceData.ghost_timestamps;

    // Start looking at the first point
    this.currentCenter = [...this.path[0]];
    this.currentBearing = 0;
    this.currentPitch = CONFIG.INITIAL_PITCH;
    this.currentZoom = CONFIG.INITIAL_ZOOM;
  }

  update(currentTime) {
    const runnerPos = interpolatePosition(
      this.path, this.runnerTs, currentTime,
    );
    const ghostPos = interpolatePosition(
      this.path, this.ghostTs, currentTime,
    );

    // Target center: midpoint between runner and ghost
    const targetCenter = [
      (runnerPos[0] + ghostPos[0]) / 2,
      (runnerPos[1] + ghostPos[1]) / 2,
    ];

    // Target bearing: direction of runner travel (look ahead)
    const lookAheadTime = currentTime + CONFIG.LOOK_AHEAD_SECONDS;
    const futurePos = interpolatePosition(
      this.path, this.runnerTs, lookAheadTime,
    );
    let targetBearing = computeBearing(runnerPos, futurePos);

    // Smooth interpolation
    this.currentCenter[0] = lerp(
      this.currentCenter[0], targetCenter[0], CONFIG.CAMERA_LERP_SPEED,
    );
    this.currentCenter[1] = lerp(
      this.currentCenter[1], targetCenter[1], CONFIG.CAMERA_LERP_SPEED,
    );
    this.currentBearing = lerpAngle(
      this.currentBearing, targetBearing, CONFIG.CAMERA_BEARING_LERP,
    );

    // Dynamic zoom: zoom out slightly when gap is large
    const gap = Math.abs(runnerPos[0] - ghostPos[0]) +
                Math.abs(runnerPos[1] - ghostPos[1]);
    const targetZoom = Math.max(14.5, CONFIG.INITIAL_ZOOM - gap * 200);
    this.currentZoom = lerp(this.currentZoom, targetZoom, 0.02);

    this.map.jumpTo({
      center: this.currentCenter,
      bearing: this.currentBearing,
      pitch: this.currentPitch,
      zoom: this.currentZoom,
    });
  }
}


// ── HUD Controller ─────────────────────────────────────────────────

class HUDController {
  constructor(raceData) {
    this.meta = raceData.meta;

    // Cache DOM references
    this.elTimer     = document.getElementById('hud-timer');
    this.elHR        = document.getElementById('hud-hr-value');
    this.elPace      = document.getElementById('hud-pace-value');
    this.elDistance   = document.getElementById('hud-distance');
    this.elGap       = document.getElementById('hud-gap');
    this.elProgress  = document.getElementById('progress-runner');
    this.elGhostMark = document.getElementById('progress-ghost');
  }

  update(state) {
    // Timer
    this.elTimer.textContent = formatTime(state.raceTime);

    // Heart rate with dynamic color
    if (state.heartrate != null) {
      this.elHR.textContent = state.heartrate;
      const hrColor = hrToColor(state.heartrate);
      this.elHR.style.color =
        `rgb(${hrColor[0]}, ${hrColor[1]}, ${hrColor[2]})`;
    } else {
      this.elHR.textContent = '--';
      this.elHR.style.color = '';
    }

    // Distance
    const distKm = (state.runnerDistance / 1000).toFixed(2);
    this.elDistance.textContent =
      `${distKm} / ${this.meta.total_distance_km.toFixed(1)} km`;

    // Gap
    const gapM = Math.round(state.gap);
    if (gapM >= 0) {
      this.elGap.textContent = `Runner +${gapM}m ahead`;
      this.elGap.className = 'hud-gap-text hud-gap-ahead';
    } else {
      this.elGap.textContent = `Ghost +${Math.abs(gapM)}m ahead`;
      this.elGap.className = 'hud-gap-text hud-gap-behind';
    }

    // Progress bar
    const totalDist = this.meta.total_distance_m;
    const runnerPct = Math.min(100, (state.runnerDistance / totalDist) * 100);
    const ghostPct  = Math.min(100, (state.ghostDistance / totalDist) * 100);
    this.elProgress.style.width = `${runnerPct}%`;
    this.elGhostMark.style.left = `${ghostPct}%`;

    // Pace (current segment pace from runner speed)
    if (state.currentPace) {
      this.elPace.textContent = state.currentPace;
    }
  }
}


// ── Animation Controller ───────────────────────────────────────────

class AnimationController {
  constructor(raceData, camera, hud, overlay) {
    this.raceData = raceData;
    this.camera = camera;
    this.hud = hud;
    this.overlay = overlay;

    this.raceDuration = raceData.meta.race_duration_s;
    this.playbackSpeed = this.raceDuration / CONFIG.TARGET_VIDEO_DURATION_S;
    this.trailLength = this.raceDuration * CONFIG.TRAIL_LENGTH_RATIO;

    this.currentTime = 0;
    this.isPlaying = false;
    this.lastFrameTime = null;

    // Pre-build trip segments (done once)
    this.runnerSegments = buildRunnerSegments(
      raceData.path,
      raceData.runner_timestamps,
      raceData.heartrates,
    );
    this.ghostTrips = buildGhostTrip(
      raceData.path,
      raceData.ghost_timestamps,
    );

    // Cumulative distance lookup (for HUD)
    this.cumDist = this._computeCumulativeDistances(raceData.path);
  }

  start() {
    this.isPlaying = true;
    this.lastFrameTime = performance.now();
    this._tick();
  }

  seekTo(time) {
    this.currentTime = Math.max(0, Math.min(time, this.raceDuration));
    this._renderFrame();
  }

  _tick() {
    if (!this.isPlaying) return;

    const now = performance.now();
    const deltaMs = now - this.lastFrameTime;
    this.lastFrameTime = now;

    // Advance race time by playback speed
    this.currentTime += (deltaMs / 1000) * this.playbackSpeed;

    if (this.currentTime >= this.raceDuration) {
      this.currentTime = this.raceDuration;
      this.isPlaying = false;
    }

    this._renderFrame();

    if (this.isPlaying) {
      requestAnimationFrame(() => this._tick());
    }
  }

  _renderFrame() {
    const t = this.currentTime;

    // Update deck.gl layers
    const layers = createLayers(
      this.runnerSegments,
      this.ghostTrips,
      t,
      this.trailLength,
    );
    this.overlay.setProps({ layers });

    // Update camera
    this.camera.update(t);

    // Compute current state for HUD
    const runnerPos = interpolatePosition(
      this.raceData.path, this.raceData.runner_timestamps, t,
    );
    const ghostPos = interpolatePosition(
      this.raceData.path, this.raceData.ghost_timestamps, t,
    );
    const hr = interpolateValue(
      this.raceData.heartrates, this.raceData.runner_timestamps, t,
    );
    const runnerDist = this._getDistanceAtTime(this.raceData.runner_timestamps, t);
    const ghostDist  = this._getDistanceAtTime(this.raceData.ghost_timestamps, t);

    // Current pace (from instantaneous speed)
    let currentPace = '--';
    const dt = 5; // look-back window in race-seconds
    if (t > dt) {
      const prevDist = this._getDistanceAtTime(this.raceData.runner_timestamps, t - dt);
      const segDist = runnerDist - prevDist;
      if (segDist > 0) {
        const paceSpKm = (dt / segDist) * 1000;
        currentPace = formatTime(paceSpKm) + ' /km';
      }
    }

    this.hud.update({
      raceTime: t,
      heartrate: hr,
      runnerDistance: runnerDist,
      ghostDistance: ghostDist,
      gap: runnerDist - ghostDist,
      currentPace,
    });
  }

  _getDistanceAtTime(timestamps, t) {
    if (t <= timestamps[0]) return 0;
    if (t >= timestamps[timestamps.length - 1]) return this.cumDist[this.cumDist.length - 1];

    let lo = 0, hi = timestamps.length - 1;
    while (lo < hi - 1) {
      const mid = (lo + hi) >> 1;
      if (timestamps[mid] <= t) lo = mid;
      else hi = mid;
    }

    const frac = (t - timestamps[lo]) / (timestamps[hi] - timestamps[lo]);
    return lerp(this.cumDist[lo], this.cumDist[hi], frac);
  }

  _computeCumulativeDistances(path) {
    const R = 6_371_008.8;
    const dists = [0];
    for (let i = 1; i < path.length; i++) {
      const [lng1, lat1] = path[i - 1];
      const [lng2, lat2] = path[i];
      const dLat = (lat2 - lat1) * Math.PI / 180;
      const dLng = (lng2 - lng1) * Math.PI / 180;
      const a = Math.sin(dLat / 2) ** 2 +
        Math.cos(lat1 * Math.PI / 180) *
        Math.cos(lat2 * Math.PI / 180) *
        Math.sin(dLng / 2) ** 2;
      const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
      dists.push(dists[i - 1] + R * c);
    }
    return dists;
  }
}


// ── Initialization ─────────────────────────────────────────────────

async function init() {
  const loadingOverlay = document.getElementById('loading-overlay');

  try {
    // 1. Load race data
    const raceData = await loadRaceData();
    console.log('[GhostRun] Race data loaded:', raceData.meta);

    // 2. Initialize MapLibre with MapTiler tiles
    const mapStyle = CONFIG.MAP_STYLE_TEMPLATE + CONFIG.MAPTILER_KEY;

    const startCenter = raceData.path[0]; // [lng, lat]

    const map = new maplibregl.Map({
      container: 'map',
      style: mapStyle,
      center: startCenter,
      zoom: CONFIG.INITIAL_ZOOM,
      pitch: CONFIG.INITIAL_PITCH,
      bearing: 0,
      antialias: true,
      attributionControl: false,
    });

    // Wait for map to load
    await new Promise((resolve, reject) => {
      map.on('load', resolve);
      map.on('error', reject);
    });

    // 3. Enable 3D terrain (MapTiler terrain RGB tiles)
    map.addSource('maptiler-dem', {
      type: 'raster-dem',
      url: `https://api.maptiler.com/tiles/terrain-rgb-v2/tiles.json?key=${CONFIG.MAPTILER_KEY}`,
      tileSize: 256,
    });
    map.setTerrain({
      source: 'maptiler-dem',
      exaggeration: CONFIG.TERRAIN_EXAGGERATION,
    });

    // 4. Add atmospheric sky layer (MapLibre sky spec)
    map.addLayer({
      id: 'sky',
      type: 'sky',
      paint: {
        'sky-type': 'atmosphere',
        'sky-atmosphere-sun': [0.0, 15.0],
        'sky-atmosphere-sun-intensity': 5,
        'sky-atmosphere-color': 'rgba(20, 20, 40, 1)',
      },
    });

    // 5. Initialize deck.gl overlay
    const deckOverlay = new deck.MapboxOverlay({
      interleaved: true,
      layers: [],
    });
    map.addControl(deckOverlay);

    // 6. Initialize controllers
    const camera = new CinematicCamera(map, raceData);
    const hud = new HUDController(raceData);
    const animator = new AnimationController(
      raceData, camera, hud, deckOverlay,
    );

    // Expose for Puppeteer frame-by-frame control
    window.__ghostrun = {
      seekTo: (t) => animator.seekTo(t),
      play: () => animator.start(),
      pause: () => { animator.isPlaying = false; },
      getRaceDuration: () => raceData.meta.race_duration_s,
      getPlaybackSpeed: () => animator.playbackSpeed,
      isReady: false,

      /**
       * Wait for MapLibre + deck.gl to finish rendering the current frame.
       * Called by Puppeteer after each seekTo() before taking a screenshot.
       */
      waitForRender: () => {
        return new Promise(resolve => {
          // First rAF: deck.gl processes the layer update
          requestAnimationFrame(() => {
            // Check MapLibre tiles
            const checkTiles = () => {
              if (map.areTilesLoaded() && !map.isMoving()) {
                // Second rAF: ensure composite is flushed to canvas
                requestAnimationFrame(resolve);
              } else {
                setTimeout(checkTiles, 50);
              }
            };
            checkTiles();
          });
        });
      },
    };

    // 7. Start mode: capture (headless) or interactive (browser)
    if (window.__CAPTURE_MODE__) {
      // ── Capture mode ────────────────────────────────────────
      // Puppeteer drives the timeline via seekTo() + waitForRender().
      // We just need to wait for the initial map tiles to fully load.
      loadingOverlay.classList.add('hidden');

      // Wait for initial terrain + base tiles
      await new Promise(resolve => {
        const check = () => {
          if (map.isStyleLoaded() && map.areTilesLoaded()) {
            resolve();
          } else {
            setTimeout(check, 200);
          }
        };
        // Give Mapbox a moment to start requesting tiles
        setTimeout(check, 1000);
      });

      // Render the first frame so the scene isn't blank
      animator.seekTo(0);
      await window.__ghostrun.waitForRender();

      window.__ghostrun.isReady = true;
      console.log('[GhostRun] CAPTURE_READY');

    } else {
      // ── Interactive mode ────────────────────────────────────
      setTimeout(() => {
        loadingOverlay.classList.add('hidden');
        window.__ghostrun.isReady = true;
        animator.start();
        console.log(
          `[GhostRun] Animation started: ${raceData.meta.race_duration_s}s race ` +
          `at ${animator.playbackSpeed.toFixed(1)}x speed`,
        );
      }, 1500);
    }

  } catch (err) {
    console.error('[GhostRun] Initialization failed:', err);
    loadingOverlay.querySelector('.loading-title').textContent = 'Error';
    loadingOverlay.querySelector('.loading-spinner').style.display = 'none';
  }
}

// Boot when DOM is ready
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}

