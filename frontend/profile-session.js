const ACTIVE_PROFILE_KEY = "medsafe_active_profile";
const DEMO_SESSION_KEY = "medsafe_demo_session";
const DEMO_PROFILES_KEY = "medsafe_demo_profiles";
const DEMO_MEDS_KEY = "medsafe_demo_meds";

const DEFAULT_DEMO_MEDICATIONS = {
  "demo-aarav": [
    { name: "Cetirizine", dosage: "10mg", freq: "once daily" },
    { name: "Ibuprofen", dosage: "400mg", freq: "as needed" },
    { name: "Multivitamin", dosage: "1 tablet", freq: "once daily" },
  ],
  "demo-meera": [
    { name: "Metformin", dosage: "500mg", freq: "twice daily" },
    { name: "Lisinopril", dosage: "10mg", freq: "once daily" },
    { name: "Aspirin", dosage: "75mg", freq: "once daily" },
    { name: "Ibuprofen", dosage: "400mg", freq: "as needed" },
  ],
  "demo-rohan": [
    { name: "Albuterol Inhaler", dosage: "2 puffs", freq: "as needed" },
    { name: "Montelukast", dosage: "5mg", freq: "once daily" },
  ],
};

const DEFAULT_DEMO_PROFILES = [
  {
    id: "demo-aarav",
    name: "Aarav",
    relationship: "Myself",
    avatarColor: "#4361ee",
    dateOfBirth: "1990-05-14",
    sex: "Male",
    weight: 72,
    allergies: ["Penicillin"],
    conditions: ["Seasonal allergies"],
    notes: "Takes daily multivitamin in the morning.",
  },
  {
    id: "demo-meera",
    name: "Meera",
    relationship: "Parent",
    avatarColor: "#0f766e",
    dateOfBirth: "1961-11-02",
    sex: "Female",
    weight: 61,
    allergies: ["Sulfa drugs"],
    conditions: ["Hypertension", "Type 2 Diabetes"],
    notes: "Checks blood pressure twice a week.",
  },
  {
    id: "demo-rohan",
    name: "Rohan",
    relationship: "Child",
    avatarColor: "#c2410c",
    dateOfBirth: "2016-03-20",
    sex: "Male",
    weight: 28,
    allergies: [],
    conditions: ["Mild asthma"],
    notes: "Keeps rescue inhaler in school bag.",
  },
];

export function isDemoSession() {
  try {
    return window.sessionStorage.getItem(DEMO_SESSION_KEY) === "1";
  } catch {
    return false;
  }
}

export function startDemoSession() {
  clearActiveProfile();
  try {
    window.sessionStorage.setItem(DEMO_SESSION_KEY, "1");
    window.sessionStorage.setItem(
      DEMO_PROFILES_KEY,
      JSON.stringify(DEFAULT_DEMO_PROFILES)
    );
    window.sessionStorage.setItem(
      DEMO_MEDS_KEY,
      JSON.stringify(DEFAULT_DEMO_MEDICATIONS)
    );
  } catch {
    // Ignore storage errors in restricted browsing modes
  }
}

export function clearDemoSession() {
  try {
    window.sessionStorage.removeItem(DEMO_SESSION_KEY);
    window.sessionStorage.removeItem(DEMO_PROFILES_KEY);
    window.sessionStorage.removeItem(DEMO_MEDS_KEY);
  } catch {
    // Ignore storage errors
  }
}

export function getDemoMedications(profileId) {
  if (!profileId) return [];
  try {
    const raw = window.sessionStorage.getItem(DEMO_MEDS_KEY);
    const map = raw ? JSON.parse(raw) : DEFAULT_DEMO_MEDICATIONS;
    if (map && Array.isArray(map[profileId])) {
      return map[profileId];
    }
    if (DEFAULT_DEMO_MEDICATIONS[profileId]) {
      return [...DEFAULT_DEMO_MEDICATIONS[profileId]];
    }
    return [];
  } catch {
    return DEFAULT_DEMO_MEDICATIONS[profileId]
      ? [...DEFAULT_DEMO_MEDICATIONS[profileId]]
      : [];
  }
}

export function saveDemoMedications(profileId, meds) {
  if (!profileId || !Array.isArray(meds)) return;
  try {
    const raw = window.sessionStorage.getItem(DEMO_MEDS_KEY);
    const map = raw ? JSON.parse(raw) : { ...DEFAULT_DEMO_MEDICATIONS };
    map[profileId] = meds;
    window.sessionStorage.setItem(DEMO_MEDS_KEY, JSON.stringify(map));
  } catch {
    // Ignore storage errors
  }
}

export function getDemoProfiles() {
  try {
    const raw = window.sessionStorage.getItem(DEMO_PROFILES_KEY);
    if (!raw) return [...DEFAULT_DEMO_PROFILES];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [...DEFAULT_DEMO_PROFILES];
  } catch {
    return [...DEFAULT_DEMO_PROFILES];
  }
}

export function saveDemoProfiles(list) {
  try {
    window.sessionStorage.setItem(DEMO_PROFILES_KEY, JSON.stringify(list));
  } catch {
    // Ignore storage errors
  }
}

export function getActiveProfile() {
  try {
    const raw = window.sessionStorage.getItem(ACTIVE_PROFILE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      parsed &&
      typeof parsed.id === "string" &&
      parsed.id.trim().length > 0 &&
      typeof parsed.name === "string" &&
      parsed.name.trim().length > 0
    ) {
      return { id: parsed.id, name: parsed.name };
    }
    return null;
  } catch {
    return null;
  }
}

export function setActiveProfile(profile) {
  if (!profile || typeof profile.id !== "string" || typeof profile.name !== "string") {
    return;
  }
  const payload = {
    id: profile.id.trim(),
    name: profile.name.trim(),
  };
  if (!payload.id || !payload.name) return;
  try {
    window.sessionStorage.setItem(ACTIVE_PROFILE_KEY, JSON.stringify(payload));
  } catch {
    // Ignore storage errors in restricted browsing modes
  }
}

export function clearActiveProfile() {
  try {
    window.sessionStorage.removeItem(ACTIVE_PROFILE_KEY);
  } catch {
    // Ignore storage errors
  }
}

export function renderActiveProfileIndicator(options = {}) {
  const { requireProfile = false, redirectTo = "/profiles.html" } = options;
  const active = getActiveProfile();

  if (!active && requireProfile) {
    window.location.replace(redirectTo);
    return null;
  }

  const container = document.getElementById("activeProfileIndicator");
  if (!container) return active;

  container.textContent = "";

  if (!active) {
    container.classList.add("hidden");
    return null;
  }

  if (isDemoSession()) {
    const demoBadge = document.createElement("span");
    demoBadge.className = "demo-pill-badge";
    demoBadge.textContent = "Demo";
    container.append(demoBadge);
  }

  const labelSpan = document.createElement("span");
  labelSpan.className = "active-profile-label";
  labelSpan.textContent = `Viewing: ${active.name}`;

  const switchLink = document.createElement("a");
  switchLink.href = "/profiles.html";
  switchLink.className = "active-profile-switch";
  switchLink.textContent = "Switch profile";

  container.append(labelSpan, switchLink);
  container.classList.remove("hidden");
  return active;
}
