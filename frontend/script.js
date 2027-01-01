/* ---------------- FIREBASE ------------------- */
import { BACKEND_URL } from "./config.js";
import { INTERACTION_NOTES } from "./interaction-notes.js";
import { initializeApp } from "https://www.gstatic.com/firebasejs/10.12.0/firebase-app.js";
import {
    getAuth,
    getRedirectResult,
    GoogleAuthProvider,
    onAuthStateChanged,
    signInWithPopup,
    signInWithRedirect,
    signOut
} from "https://www.gstatic.com/firebasejs/10.12.0/firebase-auth.js";
import {
    clearActiveProfile,
    clearDemoSession,
    getActiveProfile,
    getDemoMedications,
    getDemoProfiles,
    isDemoSession,
    renderActiveProfileIndicator,
    saveDemoMedications,
    startDemoSession
} from "./profile-session.js";

const firebaseConfig = {
    apiKey: "AIzaSyCs7rkU1Iq-KZQiPvnbaggwdpE3yBf2syE",
    authDomain: "medsafe-a2649.firebaseapp.com",
    projectId: "medsafe-a2649",
    storageBucket: "medsafe-a2649.firebasestorage.app",
    messagingSenderId: "531601779966",
    appId: "1:531601779966:web:62751319fc3db58dc589af",
};

const app = initializeApp(firebaseConfig);
const auth = getAuth(app);
const provider = new GoogleAuthProvider();
provider.setCustomParameters({ prompt: "select_account" });

/* ------------ DEMO BUTTONS ------------ */
const watchDemoBtn = document.getElementById("watchDemoBtn");
if (watchDemoBtn) {
    watchDemoBtn.addEventListener("click", (event) => {
        event.preventDefault();
        startDemoSession();
        window.location.href = "/profiles.html";
    });
}

const demoLoginBtn = document.getElementById("demoLoginBtn");
if (demoLoginBtn) {
    demoLoginBtn.addEventListener("click", () => {
        startDemoSession();
        window.location.href = "/profiles.html";
    });
}

/* ------------ LOGIN PAGE ------------ */
const googleBtn = document.getElementById("googleLoginBtn");
const loginStatus = document.getElementById("loginStatus");

if (googleBtn) {
    getRedirectResult(auth)
        .then((result) => {
            if (result && result.user) {
                clearDemoSession();
                clearActiveProfile();
                window.location.href = "/profiles.html";
            }
        })
        .catch((error) => {
            console.error(error);
            if (loginStatus) {
                loginStatus.textContent = `Google Login Failed (${error.code || "error"}). Try opening in Chrome/Safari.`;
            }
        });

    googleBtn.addEventListener("click", async () => {
        clearDemoSession();
        clearActiveProfile();
        if (loginStatus) loginStatus.textContent = "";
        try {
            await signInWithPopup(auth, provider);
            window.location.href = "/profiles.html";
        } catch (error) {
            console.error(error);
            if (
                error?.code === "auth/popup-blocked" ||
                error?.code === "auth/operation-not-supported-in-this-environment"
            ) {
                await signInWithRedirect(auth, provider);
                return;
            }
            const msg = `Google Login Failed (${error?.code || "unknown error"}).`;
            if (loginStatus) loginStatus.textContent = msg;
            alert(msg);
        }
    });
}

/* ------------ LOGOUT BUTTON ------------ */
const logoutBtn = document.getElementById("logoutBtn");

if (logoutBtn) {
    if (isDemoSession()) {
        logoutBtn.textContent = "Exit Demo";
    }
    logoutBtn.addEventListener("click", async () => {
        try {
            clearActiveProfile();
            clearDemoSession();
            await auth.authStateReady();
            if (auth.currentUser) {
                await signOut(auth);
            }
            window.location.href = "/index.html";   // FIXED FOR VERCEL
        } catch (error) {
            console.error(error);
        }
    });
}

/* ------------ MEDICATION PAGE ------------ */
let meds = [];
const medList = document.getElementById("medList");
const demoActive = isDemoSession();
const activeProfile = getActiveProfile();
const resultsBox = document.getElementById("resultsSection");
const resultsList = document.getElementById("resultsList");
const labelCheckBtn = document.getElementById("checkLabelInteractionsBtn");
const labelStatus = document.getElementById("labelCheckStatus");
const labelError = document.getElementById("labelCheckError");
const labelRetry = document.getElementById("labelCheckRetry");
const labelDisclaimer = document.getElementById("labelCheckDisclaimer");
const allergyNotice = document.getElementById("labelAllergyNotice");
const MAX_CHECK_DRUGS = 6;
let pendingLabelCheck = null;
let profileAllergies = [];
let allergyLookupFailed = false;

function syncDemoMeds() {
    if (demoActive && activeProfile) {
        saveDemoMedications(activeProfile.id, meds);
    }
}

function renderList() {
    if (!medList) return;

    medList.textContent = "";
    resetLabelResults();
    renderAllergyMatches();

    if (meds.length === 0) {
        const empty = document.createElement("p");
        empty.style.color = "#475569";
        empty.style.marginTop = "8px";
        empty.textContent = "No medicines added yet. Add at least two to compare.";
        medList.appendChild(empty);
        return;
    }

    meds.forEach((m, i) => {
        const div = document.createElement("div");
        div.className = "med-item-added";

        const info = document.createElement("div");
        const strong = document.createElement("strong");
        strong.textContent = m.name;
        const br = document.createElement("br");
        const small = document.createElement("small");
        small.textContent = `${m.dosage || ""} ${m.freq || ""}`.trim();
        info.append(strong, br, small);

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "btn btn-outline";
        removeBtn.textContent = "Remove";
        removeBtn.addEventListener("click", () => {
            meds.splice(i, 1);
            syncDemoMeds();
            renderList();
        });

        div.append(info, removeBtn);
        medList.appendChild(div);
    });
}

if (medList && demoActive && activeProfile) {
    const demoMedBanner = document.getElementById("demoMedBanner");
    const demoQuickAdd = document.getElementById("demoQuickAdd");
    if (demoMedBanner) demoMedBanner.classList.remove("hidden");
    if (demoQuickAdd) {
        demoQuickAdd.classList.remove("hidden");
        demoQuickAdd.querySelectorAll("[data-quick-med]").forEach((btn) => {
            btn.addEventListener("click", () => {
                const name = btn.getAttribute("data-quick-med") || "";
                const dosage = btn.getAttribute("data-quick-dosage") || "";
                const freq = btn.getAttribute("data-quick-freq") || "";
                const exists = meds.some(
                    (m) => m.name.toLowerCase() === name.toLowerCase()
                );
                if (!exists && name) {
                    if (meds.length >= MAX_CHECK_DRUGS) {
                        alert(`Add up to ${MAX_CHECK_DRUGS} medications per check.`);
                        return;
                    }
                    meds.push({ name, dosage, freq });
                    syncDemoMeds();
                    renderList();
                }
            });
        });
    }
    meds = getDemoMedications(activeProfile.id);
    renderList();
}

const addBtn = document.getElementById("addMedBtn");

if (addBtn) {
    addBtn.addEventListener("click", () => {
        const name = cleanDrugName(document.getElementById("medName").value);
        const dosage = document.getElementById("medDosage").value.trim();
        const freq = document.getElementById("medFreq").value;

        if ([...name].length < 2 || [...name].length > 60) {
            alert("Enter a medication name with 2 to 60 characters.");
            return;
        }

        if (meds.length >= MAX_CHECK_DRUGS) {
            alert(`Add up to ${MAX_CHECK_DRUGS} medications per check.`);
            return;
        }

        meds.push({ name, dosage, freq });
        syncDemoMeds();
        renderList();

        document.getElementById("medName").value = "";
        document.getElementById("medDosage").value = "";
        document.getElementById("medFreq").value = "";
    });
}

/* ------------ FDA LABEL CHECKER ------------ */
function cleanDrugName(name) {
    return name.replace(/[\p{Cc}\p{Cf}\p{Cs}]/gu, "").trim().replace(/\s+/g, " ");
}

function resultText(tag, text, className = "") {
    const element = document.createElement(tag);
    element.textContent = text;
    element.className = className;
    return element;
}

function setLabelMessage(element, message) {
    element.textContent = message;
    element.classList.toggle("hidden", !message);
}

function resetLabelResults() {
    if (!labelCheckBtn) return;
    pendingLabelCheck?.abort();
    pendingLabelCheck = null;
    labelCheckBtn.disabled = false;
    resultsList.textContent = "";
    resultsBox.classList.add("hidden");
    labelRetry.classList.add("hidden");
    labelDisclaimer.classList.add("hidden");
    setLabelMessage(labelStatus, "");
    setLabelMessage(labelError, "");
}

function verdictBanner(pair, text) {
    const banner = resultText("div", text, "risk-badge label-verdict");
    banner.dataset.verdict = pair.verdict;
    return banner;
}

function renderLabelExcerpt(excerpt, source) {
    const container = resultText("div", "", "label-excerpt");
    const quote = resultText("blockquote", "", "label-quote");
    const characters = Array.from(excerpt.text);
    const { matchStart, matchEnd } = excerpt;
    if (Number.isInteger(matchStart) && Number.isInteger(matchEnd)) {
        quote.append(
            resultText("span", "“" + characters.slice(0, matchStart).join("")),
            resultText("mark", characters.slice(matchStart, matchEnd).join("")),
            resultText("span", characters.slice(matchEnd).join("") + "”")
        );
    } else {
        quote.textContent = `“${excerpt.text}”`;
    }
    const classLabel = excerpt.matchType === "class" && excerpt.matchedClass
        ? ` · Matched class: ${excerpt.matchedClass}`
        : "";
    container.append(quote, resultText("p", `${source} · ${excerpt.labelDrug}${classLabel}`, "disclaimer"));
    return container;
}

const LABEL_MENTION_HEADLINE = "The FDA label mentions these together.";
const PHARMACIST_ACTION = "Ask your doctor or pharmacist.";
const RESULT_HEADLINES = {
    do_not_combine: "Do not combine.",
    ask_doctor: LABEL_MENTION_HEADLINE,
    none_found: "No mention found in the FDA label text checked.",
    cannot_check: "We couldn't check this combination."
};

function renderPairDetails(pair, note, unknownDrugs) {
    const details = resultText("details", "", "label-details");
    details.append(resultText("summary", "Details"));
    if (note) {
        const source = resultText("a", note.sourceLabel);
        source.href = note.sourceUrl;
        details.append(
            resultText("p", note.effect),
            resultText("p", `Warning signs: ${note.warningSigns}`),
            source
        );
    } else if (pair.status === "label_mention" && pair.verdict === "do_not_combine") {
        details.append(resultText("p", LABEL_MENTION_HEADLINE));
    }
    if (pair.message && !pair.missingIngredient) details.append(resultText("p", pair.message));
    if (pair.status === "not_found_in_labels") {
        details.append(resultText("p", pair.verdictText), resultText("p", pair.source, "disclaimer"));
    }
    if (pair.status === "label_mention") {
        const labels = resultText("details", "", "label-details");
        labels.append(resultText("summary", "Show FDA label text"));
        const excerpts = pair.excerpts.filter(excerpt => !excerpt.fromTable && !excerpt.clippedStart && !excerpt.clippedEnd);
        for (const excerpt of excerpts) labels.append(renderLabelExcerpt(excerpt, pair.source));
        if (!excerpts.length) {
            labels.append(resultText("p", "No complete matching sentence is available to display."));
            if (pair.labelDrug?.length) {
                labels.append(resultText("p", `${pair.source} · ${pair.labelDrug.slice(0, 3).join(", ")}`, "disclaimer"));
            }
        }
        if (pair.moreExcerptsAvailable) {
            const count = pair.moreExcerptsAvailable;
            labels.append(resultText("p", `${count} more matching ${count === 1 ? "excerpt" : "excerpts"} found.`));
        }
        if (pair.flagged_contraindicated) {
            labels.append(resultText("p", "The matching label text contains “contraindicated”. Read it in context."));
        }
        details.append(labels);
    }
    const names = [pair.drugA, pair.drugB, ...(pair.ingredientsA ?? []), ...(pair.ingredientsB ?? [])];
    for (const drug of unknownDrugs) {
        if (names.includes(drug.name)) details.append(resultText("p", `No matching FDA drug label was found for ${drug.name}.`));
    }
    for (const warning of pair.strengthWarnings ?? []) details.append(resultText("p", warning));
    return details;
}

function renderLabelResults(data) {
    const priority = ["none_found", "cannot_check", "ask_doctor", "do_not_combine"];
    const topPair = data.pairs.reduce((highest, pair) =>
        priority.indexOf(pair.verdict) > priority.indexOf(highest?.verdict) ? pair : highest, null);
    if (data.pairs.length > 1) {
        resultsList.append(verdictBanner(topPair, "Overall (most severe pair): " + topPair.verdictText));
    }

    for (const pair of data.pairs) {
        const key = [pair.drugA, pair.drugB].map(name => cleanDrugName(name).toLowerCase()).sort().join("+");
        const note = pair.status === "label_mention" ? INTERACTION_NOTES[key] : undefined;
        let headline = RESULT_HEADLINES[pair.verdict];
        if (pair.verdict === "ask_doctor" && note) headline = note.headline;
        if (pair.status === "ingredient_list_incomplete") headline = pair.verdictText;
        const card = resultText("div", "", "interaction-card");
        card.dataset.verdict = pair.verdict;
        card.append(
            resultText("h3", `${pair.drugA} + ${pair.drugB}`),
            verdictBanner(pair, headline ?? pair.verdictText),
            resultText("p", note?.action ?? PHARMACIST_ACTION)
        );
        const sourceNote = pair.missingIngredient ? pair.message : pair.sourceNote;
        if (sourceNote) card.append(resultText("small", sourceNote));
        const details = renderPairDetails(pair, note, data.unknownDrugs);
        if (details.childElementCount > 1) card.append(details);
        resultsList.append(card);
    }
    labelDisclaimer.classList.remove("hidden");
}

async function checkLabelInteractions() {
    if (pendingLabelCheck) return;
    const names = meds.map(({ name }) => cleanDrugName(name));
    const distinct = new Set(names.map((name) => name.toLowerCase().replace(/[-‐‑‒–—]/g, " ").replace(/\s+/g, " ").trim()));
    if (distinct.size < 2) {
        alert("Add at least two different medications.");
        return;
    }
    if (names.length > MAX_CHECK_DRUGS) {
        alert(`Add up to ${MAX_CHECK_DRUGS} medications per check.`);
        return;
    }
    resetLabelResults();
    resultsBox.classList.remove("hidden");
    const controller = new AbortController();
    pendingLabelCheck = controller;
    labelCheckBtn.disabled = true;
    setLabelMessage(labelStatus, "Checking FDA drug labels...");
    const timeout = window.setTimeout(() => controller.abort(), 10000);
    try {
        const response = await fetch(`${BACKEND_URL}/interactions/check`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ drugs: names }),
            signal: controller.signal
        });
        const data = await response.json();
        if (pendingLabelCheck !== controller) return;
        if (!response.ok) {
            if (Array.isArray(data.pairs)) renderLabelResults(data);
            const message = typeof data.detail === "string" ? data.detail : "Could not check FDA drug labels. Try again.";
            setLabelMessage(labelError, message);
            labelRetry.classList.remove("hidden");
            return;
        }
        renderLabelResults(data);
    } catch {
        if (pendingLabelCheck !== controller) return;
        const message = controller.signal.aborted
            ? "The FDA label check timed out. Try again."
            : "Could not check FDA drug labels. Check your connection and try again.";
        setLabelMessage(labelError, message);
        labelRetry.classList.remove("hidden");
    } finally {
        window.clearTimeout(timeout);
        if (pendingLabelCheck === controller) {
            pendingLabelCheck = null;
            labelCheckBtn.disabled = false;
            setLabelMessage(labelStatus, "");
        }
    }
}

function renderAllergyMatches() {
    if (!allergyNotice) return;
    const allergies = new Set(profileAllergies.filter((name) => typeof name === "string")
        .map((name) => name.trim().toLowerCase()));
    const matches = new Map();
    for (const { name } of meds) {
        const key = name.trim().toLowerCase();
        if (allergies.has(key)) matches.set(key, name);
    }
    let message = matches.size ? `Allergy match: ${[...matches.values()].join(", ")}` : "";
    if (allergyLookupFailed) message = "Could not load this profile's allergy list.";
    setLabelMessage(allergyNotice, message);
}

if (labelCheckBtn) {
    labelCheckBtn.addEventListener("click", checkLabelInteractions);
    labelRetry.addEventListener("click", checkLabelInteractions);

    if (demoActive) {
        profileAllergies = getDemoProfiles().find(({ id }) => id === activeProfile?.id)?.allergies ?? [];
        renderAllergyMatches();
    } else if (activeProfile) {
        onAuthStateChanged(auth, async (user) => {
            profileAllergies = [];
            allergyLookupFailed = false;
            renderAllergyMatches();
            if (!user) return;
            try {
                const { doc, getDoc, getFirestore } = await import("https://www.gstatic.com/firebasejs/10.12.0/firebase-firestore.js");
                const profile = await getDoc(doc(getFirestore(app), "users", user.uid, "profiles", activeProfile.id));
                if (auth.currentUser?.uid !== user.uid || getActiveProfile()?.id !== activeProfile.id) return;
                const allergies = profile.data()?.allergies;
                profileAllergies = Array.isArray(allergies) ? allergies : [];
                renderAllergyMatches();
            } catch {
                if (auth.currentUser?.uid === user.uid && getActiveProfile()?.id === activeProfile.id) {
                    allergyLookupFailed = true;
                    renderAllergyMatches();
                }
            }
        });
    }
}

/* ------------ CLEAR ------------ */
const clearBtn = document.getElementById("clearAllBtn");

if (clearBtn) {
    clearBtn.addEventListener("click", () => {
        meds = [];
        syncDemoMeds();
        renderList();
        resultsList.textContent = "";
        resultsBox.classList.add("hidden");
    });
}

/* ------------ ACTIVE PROFILE INDICATOR ------------ */
const requiresProfile = document.body?.dataset.requiresProfile === "true";
renderActiveProfileIndicator({ requireProfile: requiresProfile });

export { app, auth };
