import { onAuthStateChanged } from "https://www.gstatic.com/firebasejs/10.12.0/firebase-auth.js";
import {
  addDoc,
  collection,
  deleteDoc,
  doc,
  getDocs,
  getDocsFromServer,
  getFirestore,
  onSnapshot,
  orderBy,
  query,
  serverTimestamp,
  updateDoc,
  writeBatch,
} from "https://www.gstatic.com/firebasejs/10.12.0/firebase-firestore.js";
import { app, auth } from "./script.js";
import {
  clearActiveProfile,
  clearDemoSession,
  getActiveProfile,
  getDemoProfiles,
  isDemoSession,
  MEDICATION_IDS,
  renderActiveProfileIndicator,
  saveDemoProfiles,
  setActiveProfile,
  startDemoSession,
} from "./profile-session.js";

const db = getFirestore(app);

const MAX_PROFILES = 8;
const RELATIONSHIPS = [
  "Myself",
  "Spouse",
  "Child",
  "Parent",
  "Grandparent",
  "Sibling",
  "Other",
];
const AVATAR_COLORS = [
  { hex: "#4361ee", label: "Indigo" },
  { hex: "#0f766e", label: "Teal" },
  { hex: "#7209b7", label: "Purple" },
  { hex: "#c2410c", label: "Amber Orange" },
  { hex: "#0369a1", label: "Ocean Blue" },
  { hex: "#be185d", label: "Berry Rose" },
];
// Firestore Web client SDK cannot list arbitrary subcollections dynamically;
// clean up known subcollections if they already exist before deleting the profile.
const KNOWN_PROFILE_SUBCOLLECTIONS = ["interactions", "logs", "history"];

let currentUser = null;
let isDemoMode = false;
let profiles = [];
let manageMode = false;
let editingProfileId = null;
let deletingProfile = null;
let selectedColor = AVATAR_COLORS[0].hex;
let allergiesList = [];
let conditionsList = [];
let lastFocusedElement = null;
let profileLoad = 0;

const loadingEl = document.getElementById("profilesLoading");
const demoBannerEl = document.getElementById("demoModeBanner");
const logoutBtnEl = document.getElementById("logoutBtn");
const errorEl = document.getElementById("profilesError");
const retryProfilesBtn = document.getElementById("retryProfilesBtn");
const gridEl = document.getElementById("profilesGrid");
const countBadgeEl = document.getElementById("profileCountBadge");
const topAddBtn = document.getElementById("topAddProfileBtn");
const manageBtn = document.getElementById("manageProfilesBtn");
const manageBtnText = document.getElementById("manageProfilesBtnText");

const profileModal = document.getElementById("profileModal");
const profileModalTitle = document.getElementById("profileModalTitle");
const profileForm = document.getElementById("profileForm");
const profileFormError = document.getElementById("profileFormError");
const closeProfileModalBtn = document.getElementById("closeProfileModalBtn");
const cancelProfileModalBtn = document.getElementById("cancelProfileModalBtn");
const saveProfileBtn = document.getElementById("saveProfileBtn");

const nameInput = document.getElementById("profileName");
const relationshipSelect = document.getElementById("profileRelationship");
const colorPickerEl = document.getElementById("avatarColorPicker");
const dobInput = document.getElementById("profileDob");
const sexSelect = document.getElementById("profileSex");
const weightInput = document.getElementById("profileWeight");
const notesInput = document.getElementById("profileNotes");
const notesCharCount = document.getElementById("notesCharCount");

const allergyInput = document.getElementById("allergyInput");
const addAllergyBtn = document.getElementById("addAllergyBtn");
const allergyTagsEl = document.getElementById("allergyTags");

const conditionInput = document.getElementById("conditionInput");
const addConditionBtn = document.getElementById("addConditionBtn");
const conditionTagsEl = document.getElementById("conditionTags");

const deleteModal = document.getElementById("deleteProfileModal");
const deleteConfirmText = document.getElementById("deleteConfirmText");
const deleteProfileError = document.getElementById("deleteProfileError");
const cancelDeleteBtn = document.getElementById("cancelDeleteBtn");
const confirmDeleteBtn = document.getElementById("confirmDeleteBtn");
const pageRegions = document.querySelectorAll("nav, main");

function showDialog(dialog, focusTarget) {
  for (const region of pageRegions) region.inert = true;
  dialog.classList.remove("hidden");
  focusTarget.focus();
}

function hideDialog(dialog) {
  dialog.classList.add("hidden");
  for (const region of pageRegions) region.inert = false;
  if (lastFocusedElement instanceof HTMLElement) lastFocusedElement.focus();
}

function showPageError(message) {
  errorEl.textContent = message;
  errorEl.classList.remove("hidden");
}

function clearPageError() {
  errorEl.textContent = "";
  errorEl.classList.add("hidden");
}

function showFormError(message) {
  profileFormError.textContent = message;
  profileFormError.classList.remove("hidden");
  profileFormError.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function clearFormError() {
  profileFormError.textContent = "";
  profileFormError.classList.add("hidden");
}

function getInitial(name) {
  const trimmed = (name || "").trim();
  return trimmed ? trimmed.charAt(0).toUpperCase() : "?";
}

function renderColorPicker() {
  colorPickerEl.textContent = "";
  AVATAR_COLORS.forEach((preset, index) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "avatar-color-swatch";
    btn.style.backgroundColor = preset.hex;
    btn.setAttribute("role", "radio");
    btn.setAttribute("aria-label", preset.label);
    const isSelected = selectedColor === preset.hex;
    btn.setAttribute("aria-checked", String(isSelected));
    btn.tabIndex = isSelected ? 0 : -1;
    if (isSelected) {
      btn.classList.add("selected");
    }
    btn.addEventListener("click", () => {
      selectedColor = preset.hex;
      renderColorPicker();
      colorPickerEl.children[index].focus();
    });
    btn.addEventListener("keydown", (event) => {
      const direction = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      if (!direction) return;
      event.preventDefault();
      const next = (index + direction + AVATAR_COLORS.length) % AVATAR_COLORS.length;
      colorPickerEl.children[next].click();
    });
    colorPickerEl.appendChild(btn);
  });
}

function renderTagList(container, items, onRemove) {
  container.textContent = "";
  items.forEach((item, index) => {
    const chip = document.createElement("span");
    chip.className = "tag-chip";

    const label = document.createElement("span");
    label.textContent = item;

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "tag-chip-remove";
    removeBtn.setAttribute("aria-label", `Remove ${item}`);
    removeBtn.textContent = "×";
    removeBtn.addEventListener("click", () => {
      onRemove(index);
    });

    chip.append(label, removeBtn);
    container.appendChild(chip);
  });
}

function bindTagWidget(inputEl, addBtnEl, getList, setList, containerEl) {
  const redraw = () => {
    renderTagList(containerEl, getList(), (idx) => {
      const next = getList().filter((_, i) => i !== idx);
      setList(next);
      redraw();
    });
  };

  const handleAdd = () => {
    const value = inputEl.value.trim();
    if (!value) return;
    if (value.length > 60) {
      showFormError("Each tag must be 60 characters or fewer.");
      return;
    }
    const list = getList();
    if (list.length >= 50) {
      showFormError("Maximum 50 items per list.");
      return;
    }
    const duplicate = list.some((item) => item.toLowerCase() === value.toLowerCase());
    if (!duplicate) {
      setList([...list, value]);
    }
    inputEl.value = "";
    clearFormError();
    redraw();
  };

  addBtnEl.addEventListener("click", handleAdd);
  inputEl.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      event.stopPropagation();
      handleAdd();
    }
  });
  inputEl.addEventListener("keypress", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      event.stopPropagation();
    }
  });

  return redraw;
}

const redrawAllergies = bindTagWidget(
  allergyInput,
  addAllergyBtn,
  () => allergiesList,
  (next) => {
    allergiesList = next;
  },
  allergyTagsEl
);

const redrawConditions = bindTagWidget(
  conditionInput,
  addConditionBtn,
  () => conditionsList,
  (next) => {
    conditionsList = next;
  },
  conditionTagsEl
);

function openProfileModal(mode, profile = null, options = {}) {
  lastFocusedElement = document.activeElement;
  clearFormError();

  if (mode === "add" && profiles.length >= MAX_PROFILES) {
    showPageError(`Maximum ${MAX_PROFILES} profiles per account reached.`);
    return;
  }

  editingProfileId = mode === "edit" && profile ? profile.id : null;
  profileModalTitle.textContent = mode === "edit" ? "Edit profile" : "Add profile";

  nameInput.value = profile ? profile.name || "" : "";
  relationshipSelect.value =
    profile && RELATIONSHIPS.includes(profile.relationship)
      ? profile.relationship
      : options.defaultRelationship || "Myself";
  selectedColor =
    profile && AVATAR_COLORS.some((c) => c.hex === profile.avatarColor)
      ? profile.avatarColor
      : AVATAR_COLORS[profiles.length % AVATAR_COLORS.length].hex;
  dobInput.value = profile?.dateOfBirth || "";
  sexSelect.value = profile?.sex || "";
  weightInput.value =
    typeof profile?.weight === "number" ? String(profile.weight) : "";
  allergiesList = Array.isArray(profile?.allergies) ? [...profile.allergies] : [];
  conditionsList = Array.isArray(profile?.conditions) ? [...profile.conditions] : [];
  notesInput.value = profile?.notes || "";
  notesCharCount.textContent = String(notesInput.value.length);
  allergyInput.value = "";
  conditionInput.value = "";

  renderColorPicker();
  redrawAllergies();
  redrawConditions();

  showDialog(profileModal, nameInput);
}

function closeProfileModal() {
  hideDialog(profileModal);
  editingProfileId = null;
}

function openDeleteModal(profile) {
  lastFocusedElement = document.activeElement;
  deletingProfile = profile;
  deleteProfileError.textContent = "";
  deleteProfileError.classList.add("hidden");
  deleteConfirmText.textContent = `Are you sure you want to delete "${profile.name}"? This profile and its data will be permanently removed.`;
  showDialog(deleteModal, cancelDeleteBtn);
}

function closeDeleteModal() {
  if (confirmDeleteBtn.disabled) return;
  hideDialog(deleteModal);
  deletingProfile = null;
}

function renderProfiles() {
  const activeId = isDemoMode ? null : getActiveProfile()?.id;
  countBadgeEl.textContent = `${profiles.length} / ${MAX_PROFILES} profiles`;
  if (topAddBtn) {
    topAddBtn.disabled = profiles.length >= MAX_PROFILES;
  }
  gridEl.textContent = "";

  profiles.forEach((profile) => {
    const card = document.createElement("div");
    card.className = "profile-card";
    if (manageMode) {
      card.classList.add("manage-mode");
    }

    const relationship = profile.relationship || "Family";
    const selectBtn = document.createElement("button");
    selectBtn.type = "button";
    selectBtn.className = "profile-card-trigger";

    const avatar = document.createElement("div");
    avatar.className = "profile-avatar";
    avatar.style.backgroundColor = profile.avatarColor || AVATAR_COLORS[0].hex;
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = getInitial(profile.name);

    const nameEl = document.createElement("div");
    nameEl.className = "profile-card-name";
    nameEl.textContent = profile.name;

    const relEl = document.createElement("div");
    relEl.className = "profile-card-rel";
    relEl.textContent = relationship;

    selectBtn.append(avatar, nameEl, relEl);
    if (manageMode) {
      selectBtn.setAttribute("aria-label", `${profile.name} (${relationship})`);
    } else {
      const checkLabel = document.createElement("span");
      checkLabel.className = "btn btn-primary btn-sm profile-medicines-link";
      checkLabel.textContent = "Check interactions";
      selectBtn.appendChild(checkLabel);
      selectBtn.setAttribute("aria-label", `Check interactions for ${profile.name} (${relationship})`);
      selectBtn.addEventListener("click", () => {
        setActiveProfile({ id: profile.id, name: profile.name });
        window.location.href = "/medication.html";
      });
    }
    card.appendChild(selectBtn);

    if (!manageMode && profile.id === activeId) {
      const medicines = document.createElement("a");
      medicines.href = "/medications.html";
      medicines.className = "btn btn-outline btn-sm profile-medicines-link";
      medicines.textContent = "Manage medicines";
      card.appendChild(medicines);
    }

    if (manageMode) {
      const actions = document.createElement("div");
      actions.className = "profile-card-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-outline btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => {
        openProfileModal("edit", profile);
      });

      const deleteBtn = document.createElement("button");
      deleteBtn.type = "button";
      deleteBtn.className = "btn btn-danger btn-sm";
      deleteBtn.textContent = "Delete";
      deleteBtn.addEventListener("click", () => {
        openDeleteModal(profile);
      });

      actions.append(editBtn, deleteBtn);
      card.appendChild(actions);
    }

    gridEl.appendChild(card);
  });

  // Add profile card
  const addCard = document.createElement("div");
  addCard.className = "profile-card profile-add-card";

  const addTrigger = document.createElement("button");
  addTrigger.type = "button";
  addTrigger.className = "profile-card-trigger";
  const atLimit = profiles.length >= MAX_PROFILES;
  addTrigger.disabled = atLimit;
  addTrigger.setAttribute(
    "aria-label",
    atLimit ? "Maximum 8 profiles reached" : "Add profile"
  );

  const addIcon = document.createElement("div");
  addIcon.className = "profile-avatar profile-add-avatar";
  addIcon.setAttribute("aria-hidden", "true");
  addIcon.textContent = "+";

  const addLabel = document.createElement("div");
  addLabel.className = "profile-card-name";
  addLabel.textContent = atLimit ? "Profile limit reached" : "Add profile";

  const addSub = document.createElement("div");
  addSub.className = "profile-card-rel";
  addSub.textContent = atLimit ? `Max ${MAX_PROFILES} profiles` : "Up to 8 per account";

  addTrigger.append(addIcon, addLabel, addSub);
  if (!atLimit) {
    addTrigger.addEventListener("click", () => {
      openProfileModal("add", null, {
        defaultRelationship: profiles.length === 0 ? "Myself" : "Other",
      });
    });
  }

  addCard.appendChild(addTrigger);
  gridEl.appendChild(addCard);
}

function readProfilesFromServer(profileQuery) {
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => finish(reject, new Error("Profile load timed out")), 10000);
    const unsubscribe = onSnapshot(profileQuery, { includeMetadataChanges: true }, (snapshot) => {
      if (!snapshot.metadata.fromCache) finish(resolve, snapshot);
    }, (error) => finish(reject, error));
    function finish(callback, result) {
      window.clearTimeout(timeout);
      unsubscribe();
      callback(result);
    }
  });
}

async function loadProfiles(uid) {
  const load = ++profileLoad;
  loadingEl.classList.remove("hidden");
  gridEl.classList.add("hidden");
  topAddBtn.disabled = true;
  manageBtn.disabled = true;
  retryProfilesBtn.classList.add("hidden");
  clearPageError();

  try {
    if (isDemoMode) {
      profiles = getDemoProfiles();
    } else {
      const profilesRef = collection(db, "users", uid, "profiles");
      const q = query(profilesRef, orderBy("createdAt", "asc"));
      const snapshot = await readProfilesFromServer(q);
      if (load !== profileLoad) return;

      profiles = snapshot.docs.map((docSnap) => ({
        id: docSnap.id,
        ...docSnap.data(),
      }));
    }

    // Sync active profile session name if renamed or remove if deleted
    const active = getActiveProfile();
    if (active) {
      const matched = profiles.find((p) => p.id === active.id);
      if (!matched) {
        clearActiveProfile();
      } else if (matched.name !== active.name) {
        setActiveProfile({ id: matched.id, name: matched.name });
      }
    }
    renderActiveProfileIndicator({ requireProfile: false });

    loadingEl.classList.add("hidden");
    gridEl.classList.remove("hidden");
    manageBtn.disabled = false;
    renderProfiles();

    if (profiles.length === 0) {
      openProfileModal("add", null, { defaultRelationship: "Myself" });
    }
  } catch (err) {
    if (load !== profileLoad) return;
    loadingEl.classList.add("hidden");
    showPageError("We couldn't load your profiles. Check your internet connection and try again.");
    retryProfilesBtn.classList.remove("hidden");
  }
}

function validateAndBuildPayload() {
  const name = nameInput.value.trim();
  if (!name) {
    showFormError("Profile name is required.");
    nameInput.focus();
    return null;
  }
  if (name.length > 40) {
    showFormError("Name must be 40 characters or fewer.");
    nameInput.focus();
    return null;
  }

  const relationship = RELATIONSHIPS.includes(relationshipSelect.value)
    ? relationshipSelect.value
    : "Other";

  const avatarColor = AVATAR_COLORS.some((c) => c.hex === selectedColor)
    ? selectedColor
    : AVATAR_COLORS[0].hex;

  const dateOfBirth = dobInput.value.trim();
  if (dateOfBirth) {
    const parsedDob = new Date(`${dateOfBirth}T00:00:00`);
    const today = new Date();
    if (Number.isNaN(parsedDob.getTime()) || parsedDob > today) {
      showFormError("Date of birth cannot be in the future.");
      dobInput.focus();
      return null;
    }
  }

  const sex = sexSelect.value;

  let weight = null;
  const weightRaw = weightInput.value.trim();
  if (weightRaw !== "") {
    const parsedWeight = Number(weightRaw);
    if (!Number.isFinite(parsedWeight) || parsedWeight <= 0 || parsedWeight > 500) {
      showFormError("Weight must be a number between 0.5 and 500 kg.");
      weightInput.focus();
      return null;
    }
    weight = Math.round(parsedWeight * 10) / 10;
  }

  const notes = notesInput.value.trim();
  if (notes.length > 500) {
    showFormError("Notes must be 500 characters or fewer.");
    notesInput.focus();
    return null;
  }

  const payload = {
    name,
    relationship,
    avatarColor,
    dateOfBirth,
    sex,
    allergies: [...allergiesList],
    conditions: [...conditionsList],
    notes,
    updatedAt: serverTimestamp(),
  };

  if (weight !== null) {
    payload.weight = weight;
  } else {
    payload.weight = null;
  }

  return payload;
}

profileForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!currentUser && !isDemoMode) return;

  if (document.activeElement === allergyInput) {
    addAllergyBtn.click();
    return;
  }
  if (document.activeElement === conditionInput) {
    addConditionBtn.click();
    return;
  }

  clearFormError();

  // Flush any tag text the user typed without pressing Enter/Add before saving
  if (allergyInput.value.trim()) {
    addAllergyBtn.click();
    if (!profileFormError.classList.contains("hidden")) return;
  }
  if (conditionInput.value.trim()) {
    addConditionBtn.click();
    if (!profileFormError.classList.contains("hidden")) return;
  }

  if (!editingProfileId && profiles.length >= MAX_PROFILES) {
    showFormError(`You can store at most ${MAX_PROFILES} profiles per account.`);
    return;
  }

  const payload = validateAndBuildPayload();
  if (!payload) return;

  saveProfileBtn.disabled = true;
  saveProfileBtn.textContent = "Saving...";

  try {
    if (isDemoMode) {
      const current = getDemoProfiles();
      if (editingProfileId) {
        const updated = current.map((p) =>
          p.id === editingProfileId ? { ...p, ...payload, id: editingProfileId } : p
        );
        saveDemoProfiles(updated);

        const active = getActiveProfile();
        if (active && active.id === editingProfileId) {
          setActiveProfile({ id: editingProfileId, name: payload.name });
        }
      } else {
        const newId = `demo-${Date.now()}`;
        saveDemoProfiles([...current, { ...payload, id: newId }]);
      }
    } else if (editingProfileId) {
      const profileRef = doc(db, "users", currentUser.uid, "profiles", editingProfileId);
      await updateDoc(profileRef, payload);

      const active = getActiveProfile();
      if (active && active.id === editingProfileId) {
        setActiveProfile({ id: editingProfileId, name: payload.name });
      }
    } else {
      const profilesRef = collection(db, "users", currentUser.uid, "profiles");
      await addDoc(profilesRef, {
        ...payload,
        createdAt: serverTimestamp(),
      });
    }

    closeProfileModal();
    await loadProfiles(currentUser ? currentUser.uid : null);
  } catch (err) {
    console.error("Failed to save profile:", err);
    const code = err && err.code ? ` (${err.code})` : "";
    showFormError(`Could not save profile${code}. Check your connection and try again.`);
  } finally {
    saveProfileBtn.disabled = false;
    saveProfileBtn.textContent = "Save profile";
  }
});

async function deleteKnownSubcollections(uid, profileId) {
  for (const subName of KNOWN_PROFILE_SUBCOLLECTIONS) {
    const subCol = collection(db, "users", uid, "profiles", profileId, subName);
    const snap = await getDocs(subCol);
    for (const subDoc of snap.docs) {
      await deleteDoc(subDoc.ref);
    }
  }
}

confirmDeleteBtn.addEventListener("click", async () => {
  if ((!currentUser && !isDemoMode) || !deletingProfile) return;
  confirmDeleteBtn.disabled = true;
  confirmDeleteBtn.textContent = "Deleting...";
  deleteProfileError.classList.add("hidden");
  const profileId = deletingProfile.id;

  try {
    if (isDemoMode) {
      const remaining = getDemoProfiles().filter((p) => p.id !== profileId);
      saveDemoProfiles(remaining);
    } else {
      const { uid } = currentUser;
      const profileRef = doc(db, "users", uid, "profiles", profileId);
      await deleteKnownSubcollections(uid, profileId);
      const medications = collection(profileRef, "medications");
      const existing = await getDocsFromServer(medications);
      const batch = writeBatch(db);
      // Delete every creatable slot, including any filled since the query.
      const medicationIds = new Set([...MEDICATION_IDS, ...existing.docs.map((entry) => entry.id)]);
      for (const id of medicationIds) batch.delete(doc(medications, id));
      batch.delete(profileRef);
      await batch.commit();
    }

    const active = getActiveProfile();
    if (active && active.id === profileId) {
      clearActiveProfile();
    }

    confirmDeleteBtn.disabled = false;
    closeDeleteModal();
    await loadProfiles(currentUser ? currentUser.uid : null);
  } catch (err) {
    console.error("Failed to delete profile:", err);
    deleteProfileError.textContent =
      "Could not delete this profile. Please try again.";
    deleteProfileError.classList.remove("hidden");
  } finally {
    confirmDeleteBtn.disabled = false;
    confirmDeleteBtn.textContent = "Delete permanently";
  }
});

if (topAddBtn) {
  topAddBtn.addEventListener("click", () => {
    openProfileModal("add", null, {
      defaultRelationship: profiles.length === 0 ? "Myself" : "Other",
    });
  });
}

manageBtn.addEventListener("click", () => {
  manageMode = !manageMode;
  manageBtn.setAttribute("aria-pressed", String(manageMode));
  manageBtnText.textContent = manageMode ? "Done" : "Manage profiles";
  renderProfiles();
});

retryProfilesBtn.addEventListener("click", () => {
  if (currentUser || isDemoMode) loadProfiles(currentUser?.uid);
});

notesInput.addEventListener("input", () => {
  notesCharCount.textContent = String(notesInput.value.length);
});

closeProfileModalBtn.addEventListener("click", closeProfileModal);
cancelProfileModalBtn.addEventListener("click", closeProfileModal);
cancelDeleteBtn.addEventListener("click", closeDeleteModal);

profileModal.addEventListener("click", (event) => {
  if (event.target === profileModal) {
    closeProfileModal();
  }
});

deleteModal.addEventListener("click", (event) => {
  if (event.target === deleteModal) {
    closeDeleteModal();
  }
});

document.addEventListener("keydown", (event) => {
  const dialog = [deleteModal, profileModal].find((element) => !element.classList.contains("hidden"));
  if (!dialog) return;
  if (event.key === "Escape") {
    if (dialog === deleteModal) closeDeleteModal();
    else closeProfileModal();
  } else if (event.key === "Tab") {
    const controls = [...dialog.querySelectorAll("button, input, select, textarea")]
      .filter((control) => !control.disabled && control.tabIndex >= 0 && control.getClientRects().length);
    const first = controls[0];
    const last = controls.at(-1);
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }
});

const urlParams = new URLSearchParams(window.location.search);
if (urlParams.get("demo") === "1") {
  startDemoSession();
  window.history.replaceState({}, "", "/profiles.html");
}

onAuthStateChanged(auth, (user) => {
  if (isDemoSession()) {
    isDemoMode = true;
    currentUser = null;
    if (demoBannerEl) demoBannerEl.classList.remove("hidden");
    if (logoutBtnEl) logoutBtnEl.textContent = "Exit Demo";
    loadProfiles(null);
    return;
  }

  if (user) {
    isDemoMode = false;
    currentUser = user;
    if (demoBannerEl) demoBannerEl.classList.add("hidden");
    if (logoutBtnEl) logoutBtnEl.textContent = "Logout";
    loadProfiles(user.uid);
    return;
  }

  clearActiveProfile();
  window.location.replace("/login.html");
});
