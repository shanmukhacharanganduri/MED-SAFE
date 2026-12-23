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
    isDemoSession,
    renderActiveProfileIndicator,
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

function renderList() {
    if (!medList) return;

    medList.innerHTML = "";

    meds.forEach((m, i) => {
        const div = document.createElement("div");
        div.className = "med-item-added";

        div.innerHTML = `
            <div>
                <strong>${m.name}</strong><br>
                <small>${m.dosage || ""} ${m.freq || ""}</small>
            </div>
            <button class="btn btn-outline" onclick="removeMed(${i})">Remove</button>
        `;

        medList.appendChild(div);
    });
}

window.removeMed = function (i) {
    meds.splice(i, 1);
    renderList();
};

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
        renderList();

        document.getElementById("medName").value = "";
        document.getElementById("medDosage").value = "";
        document.getElementById("medFreq").value = "";
    });
}

/* ------------ API CALL ------------ */
const checkBtn = document.getElementById("checkInteractionsBtn");
const resultsBox = document.getElementById("resultsSection");
const resultsList = document.getElementById("resultsList");

if (checkBtn) {
    checkBtn.addEventListener("click", async () => {

        resultsList.innerHTML = "";
        resultsBox.classList.remove("hidden");

        if (meds.length < 2) {
            alert("Add at least two medications.");
            return;
        }

        let pairs = [];
        for (let i = 0; i < meds.length; i++) {
            for (let j = i + 1; j < meds.length; j++) {
                pairs.push([meds[i].name, meds[j].name]);
            }
        }

        for (let [d1, d2] of pairs) {
            try {
                const response = await fetch(API_URL, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json"
                    },
                    body: JSON.stringify({
                        drug1: d1,
                        drug2: d2
                    })
                });

                const data = await response.json();

                if (data.success) {
                    showResult(data.data);
                } else {
                    showError(data.error || "Unknown API error.");
                }

            } catch (error) {
                console.error(error);
                showError("API request failed.");
            }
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
        renderList();
        resultsList.innerHTML = "";
        resultsBox.classList.add("hidden");
    });
}

/* ------------ ACTIVE PROFILE INDICATOR ------------ */
const requiresProfile = document.body?.dataset.requiresProfile === "true";
renderActiveProfileIndicator({ requireProfile: requiresProfile });

export { app, auth };
