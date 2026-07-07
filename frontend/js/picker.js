/* ═══════════════════════════════════════════════════════════════
   GhostRun 3D — Activity Picker Logic

   Flow:
     1. Check URL for athlete_id (set by OAuth callback redirect).
     2. If present: fetch /activities?athlete_id=... and render list.
     3. If absent: show the "Connect with Strava" button.
     4. Clicking an activity navigates to the renderer with params.
   ═══════════════════════════════════════════════════════════════ */

// ── Utility ────────────────────────────────────────────────────────

function formatDistance(meters) {
  if (meters >= 1000) return (meters / 1000).toFixed(2) + ' km';
  return Math.round(meters) + ' m';
}

function formatDuration(seconds) {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${s}s`;
}

function formatDate(isoString) {
  const d = new Date(isoString);
  return d.toLocaleDateString(undefined, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
}

function activityTypeIcon(type) {
  const map = {
    'Run': { emoji: '\u{1F3C3}', cls: '' },
    'Walk': { emoji: '\u{1F6B6}', cls: 'walk' },
    'Hike': { emoji: '\u26F0\uFE0F', cls: 'walk' },
    'Ride': { emoji: '\u{1F6B4}', cls: 'ride' },
    'VirtualRide': { emoji: '\u{1F6B4}', cls: 'ride' },
    'Swim': { emoji: '\u{1F3CA}', cls: '' },
  };
  return map[type] || { emoji: '\u{1F3C3}', cls: '' };
}

function formatPace(seconds, meters) {
  if (!meters || meters === 0) return '--';
  const pacePerKm = seconds / (meters / 1000);
  const m = Math.floor(pacePerKm / 60);
  const s = Math.floor(pacePerKm % 60);
  return `${m}:${s.toString().padStart(2, '0')} /km`;
}


// ── DOM References ─────────────────────────────────────────────────

const connectSection = document.getElementById('connect-section');
const paceSection = document.getElementById('pace-section');
const activitiesSection = document.getElementById('activities-section');
const activitiesList = document.getElementById('activities-list');
const loadingIndicator = document.getElementById('loading-indicator');
const emptyMsg = document.getElementById('empty-msg');
const targetPaceInput = document.getElementById('target-pace');


// ── Render ─────────────────────────────────────────────────────────

function renderActivities(activities, athleteId) {
  activitiesList.innerHTML = '';

  if (activities.length === 0) {
    emptyMsg.style.display = '';
    return;
  }

  const pace = targetPaceInput.value.trim() || '6:00';

  for (const act of activities) {
    const icon = activityTypeIcon(act.type);

    const card = document.createElement('a');
    card.className = 'activity-card';
    card.href = `/index.html?activity_id=${act.id}&athlete_id=${athleteId}&pace=${encodeURIComponent(pace + ' /km')}`;

    card.innerHTML = `
      <div class="activity-icon ${icon.cls}">${icon.emoji}</div>
      <div class="activity-details">
        <div class="activity-name">${act.name}</div>
        <div class="activity-meta">
          <span>${formatDate(act.start_date_local || act.start_date)}</span>
          <span>${formatDistance(act.distance)}</span>
          <span>${formatDuration(act.moving_time)}</span>
          <span>${formatPace(act.moving_time, act.distance)}</span>
        </div>
      </div>
      <div class="activity-arrow">&rsaquo;</div>
    `;

    // Update href dynamically when pace changes
    card.addEventListener('click', (e) => {
      const currentPace = targetPaceInput.value.trim() || '6:00';
      card.href = `/index.html?activity_id=${act.id}&athlete_id=${athleteId}&pace=${encodeURIComponent(currentPace + ' /km')}`;
    });

    activitiesList.appendChild(card);
  }
}


// ── Init ───────────────────────────────────────────────────────────

async function init() {
  const params = new URLSearchParams(window.location.search);
  const athleteId = params.get('athlete_id');

  if (!athleteId) {
    // No athlete — show connect button
    connectSection.style.display = '';
    return;
  }

  // Athlete is authenticated — hide connect, show picker
  connectSection.style.display = 'none';
  paceSection.style.display = '';
  activitiesSection.style.display = '';
  loadingIndicator.style.display = '';

  try {
    const resp = await fetch(`/activities?athlete_id=${athleteId}`);
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${resp.status}`);
    }

    const activities = await resp.json();
    loadingIndicator.style.display = 'none';
    renderActivities(activities, athleteId);

  } catch (err) {
    loadingIndicator.style.display = 'none';
    emptyMsg.textContent = `Error loading activities: ${err.message}`;
    emptyMsg.style.display = '';
    console.error('[Picker] Failed to load activities:', err);
  }
}

init();
