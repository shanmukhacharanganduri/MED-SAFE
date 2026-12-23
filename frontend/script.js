/* ---------------- FIREBASE ------------------- */
import { initializeApp } from "https://www.gstatic.com/firebasejs/10.12.0/firebase-app.js";
import {
    getAuth,
    getRedirectResult,
    GoogleAuthProvider,
    signInWithPopup,
    signInWithRedirect,
    signOut
} from "https://www.gstatic.com/firebasejs/10.12.0/firebase-auth.js";
import {
    clearActiveProfile,
    clearDemoSession,
    getActiveProfile,
    getDemoMedications,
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

/* ------------ BACKEND API (HF SPACE) ------------ */
const API_URL = "https://indrasr-medsafe.hf.space/predict";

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

const DEMO_PAIR_RULES = {
    "aspirin|ibuprofen": {
        interaction_level: "Moderate Interaction",
        summary: "Taking ibuprofen with aspirin can irritate the stomach lining and may reduce low-dose aspirin's heart-protective effect.",
        source: "Demo reference note (FDA/DailyMed NSAID labeling concepts)"
    },
    "ibuprofen|warfarin": {
        interaction_level: "High Potential Interaction",
        summary: "Major interaction: combining an NSAID like ibuprofen with warfarin can significantly increase bleeding risk.",
        source: "Demo reference note (FDA Warfarin / NSAID labeling concepts)"
    },
    "aspirin|warfarin": {
        interaction_level: "High Potential Interaction",
        summary: "Major interaction: combining aspirin and warfarin increases the risk of serious gastrointestinal or internal bleeding.",
        source: "Demo reference note (FDA Anticoagulant labeling concepts)"
    },
    "ibuprofen|lisinopril": {
        interaction_level: "Moderate Interaction",
        summary: "NSAIDs like ibuprofen may reduce the blood-pressure-lowering effect of lisinopril and add stress on the kidneys.",
        source: "Demo reference note (ACE inhibitor + NSAID labeling concepts)"
    },
    "aspirin|lisinopril": {
        interaction_level: "Low / Monitor",
        summary: "Low-dose aspirin (75-81mg) is commonly co-prescribed with lisinopril, though higher NSAID doses may blunt blood pressure control.",
        source: "Demo reference note"
    },
    "lisinopril|metformin": {
        interaction_level: "Low / No Expected Interaction",
        summary: "Frequently prescribed together for blood pressure and blood sugar management. Monitor routine kidney labs as advised by your doctor.",
        source: "Demo reference note"
    },
    "ibuprofen|metformin": {
        interaction_level: "Low / Monitor",
        summary: "No direct interaction in occasional short-term use, though dehydration or kidney strain from frequent NSAID use should be discussed with a doctor.",
        source: "Demo reference note"
    },
    "aspirin|metformin": {
        interaction_level: "Low / No Expected Interaction",
        summary: "No major interaction at standard low aspirin doses; monitor blood sugar as usual.",
        source: "Demo reference note"
    },
    "clopidogrel|omeprazole": {
        interaction_level: "High Potential Interaction",
        summary: "Omeprazole can reduce activation of clopidogrel (CYP2C19 inhibition), potentially lowering its antiplatelet protection.",
        source: "Demo reference note (FDA Clopidogrel boxed/label warning)"
    },
    "cetirizine|ibuprofen": {
        interaction_level: "Low / No Expected Interaction",
        summary: "No known significant interaction between cetirizine and ibuprofen.",
        source: "Demo reference note"
    },
    "cetirizine|multivitamin": {
        interaction_level: "Low / No Expected Interaction",
        summary: "No known significant interaction.",
        source: "Demo reference note"
    },
    "ibuprofen|multivitamin": {
        interaction_level: "Low / No Expected Interaction",
        summary: "No known significant interaction.",
        source: "Demo reference note"
    },
    "albuterol inhaler|montelukast": {
        interaction_level: "Low / No Expected Interaction",
        summary: "Commonly used together in asthma care plans without a negative drug-drug interaction.",
        source: "Demo reference note"
    },
    "ibuprofen|paracetamol": {
        interaction_level: "Low / Monitor",
        summary: "Different mechanisms; sometimes alternated when advised by a doctor, though total doses and stomach/liver limits must be respected.",
        source: "Demo reference note"
    },
    "metformin|warfarin": {
        interaction_level: "Low / Monitor",
        summary: "No direct major interaction between metformin and warfarin; keep INR and routine blood tests monitored as directed by your doctor.",
        source: "Demo reference note"
    },
    "lisinopril|warfarin": {
        interaction_level: "Low / No Expected Interaction",
        summary: "No direct interaction expected between lisinopril and warfarin; monitor blood pressure and INR per your care plan.",
        source: "Demo reference note"
    }
};

function normalizePairKey(drugA, drugB) {
    return [drugA.trim().toLowerCase(), drugB.trim().toLowerCase()]
        .sort()
        .join("|");
}

function syncDemoMeds() {
    if (demoActive && activeProfile) {
        saveDemoMedications(activeProfile.id, meds);
    }
}

function renderList() {
    if (!medList) return;

    medList.innerHTML = "";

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
        const name = document.getElementById("medName").value.trim();
        const dosage = document.getElementById("medDosage").value.trim();
        const freq = document.getElementById("medFreq").value;

        if (!name) {
            alert("Enter medication name!");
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

/* ------------ API CALL / DEMO COMPARISON ------------ */
const checkBtn = document.getElementById("checkInteractionsBtn");
const resultsBox = document.getElementById("resultsSection");
const resultsList = document.getElementById("resultsList");

function showDemoResult(drug1, drug2, entry) {
    const card = document.createElement("div");
    card.className = "interaction-card";

    const levelLower = entry.interaction_level.toLowerCase();
    let badgeClass = "risk-moderate";
    if (levelLower.includes("high")) {
        card.classList.add("high");
        badgeClass = "risk-high";
    } else if (levelLower.includes("low")) {
        card.classList.add("low");
        badgeClass = "risk-low";
    }

    const badge = document.createElement("div");
    badge.className = `risk-badge ${badgeClass}`;
    badge.textContent = entry.interaction_level;

    const title = document.createElement("h3");
    title.textContent = `${drug1} + ${drug2}`;

    const summary = document.createElement("p");
    summary.textContent = entry.summary;

    const source = document.createElement("p");
    source.className = "disclaimer";
    source.textContent = `${entry.source} — Demo preview only, not medical advice.`;

    card.append(badge, title, summary, source);
    resultsList.appendChild(card);
}

if (checkBtn) {
    checkBtn.addEventListener("click", async () => {

        resultsList.innerHTML = "";
        resultsBox.classList.remove("hidden");

        if (meds.length < 2) {
            alert("Add at least two medications.");
            return;
        }

        const pairs = [];
        for (let i = 0; i < meds.length; i++) {
            for (let j = i + 1; j < meds.length; j++) {
                pairs.push([meds[i].name, meds[j].name]);
            }
        }

        checkBtn.disabled = true;
        const originalText = checkBtn.textContent;
        checkBtn.textContent = "Comparing...";

        try {
            for (const [d1, d2] of pairs) {
                if (demoActive) {
                    const key = normalizePairKey(d1, d2);
                    const demoMatch = DEMO_PAIR_RULES[key];
                    if (demoMatch) {
                        showDemoResult(d1, d2, demoMatch);
                        continue;
                    }
                }

                try {
                    const controller = new AbortController();
                    const timerId = window.setTimeout(() => controller.abort(), 7000);
                    const response = await fetch(API_URL, {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json"
                        },
                        body: JSON.stringify({
                            drug1: d1,
                            drug2: d2
                        }),
                        signal: controller.signal
                    });
                    window.clearTimeout(timerId);

                    const data = await response.json();

                    if (data.success) {
                        showResult(data.data);
                    } else if (demoActive) {
                        showDemoResult(d1, d2, {
                            interaction_level: "Demo Comparison Unavailable",
                            summary: `No built-in demo rule for ${d1} + ${d2}, and the backend returned an error. Ask your doctor or pharmacist.`,
                            source: "Demo fallback"
                        });
                    } else {
                        showError(data.error || "Unknown API error.");
                    }

                } catch (error) {
                    if (demoActive) {
                        showDemoResult(d1, d2, {
                            interaction_level: "Demo Comparison (Custom Pair)",
                            summary: `No built-in demo rule for ${d1} + ${d2}, and the live backend is currently unreachable or waking up. Always verify custom pairs with a doctor or pharmacist.`,
                            source: "Demo fallback"
                        });
                    } else {
                        console.error(error);
                        showError("API request failed.");
                    }
                }
            }
        } finally {
            checkBtn.disabled = false;
            checkBtn.textContent = originalText;
        }
    });
}

function showResult(d) {
    const card = document.createElement("div");
    card.className = "interaction-card";

    card.innerHTML = `
        <h3>${d.drug1} + ${d.drug2}</h3>
        <p><strong>Risk:</strong> ${d.interaction_level}</p>
        <p><strong>Similarity:</strong> ${d.similarity.toFixed(3)}</p>
        <p><strong>BioBERT:</strong> ${d.bio_bert_message}</p>
        <p><strong>FLAN Explanation:</strong> ${d.flan_explanation}</p>
    `;

    resultsList.appendChild(card);
}

function showError(message) {
    const card = document.createElement("div");
    card.className = "interaction-card";
    card.style.border = "2px solid red";

    card.innerHTML = `
        <p><strong>Error:</strong> ${message}</p>
    `;

    resultsList.appendChild(card);
}

/* ------------ CLEAR ------------ */
const clearBtn = document.getElementById("clearAllBtn");

if (clearBtn) {
    clearBtn.addEventListener("click", () => {
        meds = [];
        syncDemoMeds();
        renderList();
        resultsList.innerHTML = "";
        resultsBox.classList.add("hidden");
    });
}

/* ------------ ACTIVE PROFILE INDICATOR ------------ */
const requiresProfile = document.body?.dataset.requiresProfile === "true";
renderActiveProfileIndicator({ requireProfile: requiresProfile });

export { app, auth };
