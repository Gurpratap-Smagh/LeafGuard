const el = {
  systemMenuWrap: document.getElementById("systemMenuWrap"),
  systemMenuBtn: document.getElementById("systemMenuBtn"),
  systemMenuLabel: document.getElementById("systemMenuLabel"),
  systemMenu: document.getElementById("systemMenu"),
  fontDecBtn: document.getElementById("fontDecBtn"),
  fontIncBtn: document.getElementById("fontIncBtn"),
  openParentBtn: document.getElementById("openParentBtn"),
  openParentLabel: document.getElementById("openParentLabel"),
  lockBtnIcon: document.getElementById("lockBtnIcon"),
  leafguardView: document.getElementById("leafguardView"),
  hvacView: document.getElementById("hvacView"),
  heroCard: document.getElementById("heroCard"),
  heroIcon: document.getElementById("heroIcon"),
  heroTitle: document.getElementById("heroTitle"),
  heroBody: document.getElementById("heroBody"),
  heroBadge: document.getElementById("heroBadge"),
  soilLabel: document.getElementById("soilLabel"),
  soilFill: document.getElementById("soilFill"),
  soilBarRole: document.getElementById("soilBarRole"),
  soilValue: document.getElementById("soilValue"),
  buzzerLabel: document.getElementById("buzzerLabel"),
  buzzerFill: document.getElementById("buzzerFill"),
  buzzerBarRole: document.getElementById("buzzerBarRole"),
  buzzerValue: document.getElementById("buzzerValue"),
  comfortLabel: document.getElementById("comfortLabel"),
  comfortFill: document.getElementById("comfortFill"),
  comfortBarRole: document.getElementById("comfortBarRole"),
  comfortValue: document.getElementById("comfortValue"),
  hvacHeroCard: document.getElementById("hvacHeroCard"),
  hvacHeroTitle: document.getElementById("hvacHeroTitle"),
  hvacHeroBody: document.getElementById("hvacHeroBody"),
  hvacHeroBadge: document.getElementById("hvacHeroBadge"),
  targetTempBadge: document.getElementById("targetTempBadge"),
  comfortStatusMsg: document.getElementById("comfortStatusMsg"),
  btnFeelCold: document.getElementById("btnFeelCold"),
  btnFeelHot: document.getElementById("btnFeelHot"),
  cooldownHint: document.getElementById("cooldownHint"),
  hvacTempPill: document.getElementById("hvacTempPill"),
  hvacTempFill: document.getElementById("hvacTempFill"),
  hvacTempReadout: document.getElementById("hvacTempReadout"),
  redLedPill: document.getElementById("redLedPill"),
  redLedFill: document.getElementById("redLedFill"),
  redLedText: document.getElementById("redLedText"),
  blueLedPill: document.getElementById("blueLedPill"),
  blueLedFill: document.getElementById("blueLedFill"),
  blueLedText: document.getElementById("blueLedText"),
  hvacLockTimer: document.getElementById("hvacLockTimer"),
  hvacLockedBox: document.getElementById("hvacLockedBox"),
  hvacUnlockBtn: document.getElementById("hvacUnlockBtn"),
  hvacUnlockedBox: document.getElementById("hvacUnlockedBox"),
  hvacUnlockBadge: document.getElementById("hvacUnlockBadge"),
  targetDownBtn: document.getElementById("targetDownBtn"),
  targetUpBtn: document.getElementById("targetUpBtn"),
  parentTargetDisplay: document.getElementById("parentTargetDisplay"),
  openFullSettingsBtn: document.getElementById("openFullSettingsBtn"),
  freshnessText: document.getElementById("freshnessText"),
  notesList: document.getElementById("notesList"),
  drawerBackdrop: document.getElementById("drawerBackdrop"),
  parentDrawer: document.getElementById("parentDrawer"),
  closeDrawerBtn: document.getElementById("closeDrawerBtn"),
  pinForm: document.getElementById("pinForm"),
  pinInput: document.getElementById("pinInput"),
  pinFeedback: document.getElementById("pinFeedback"),
  unlockedPanel: document.getElementById("unlockedPanel"),
  lockBtn: document.getElementById("lockBtn"),
  sessionTimerCaption: document.getElementById("sessionTimerCaption"),
  autoResumeBtn: document.getElementById("autoResumeBtn"),
  drawerNowTemp: document.getElementById("drawerNowTemp"),
  drawerTargetTemp: document.getElementById("drawerTargetTemp"),
  thermoSlider: document.getElementById("thermoSlider"),
  minTempInput: document.getElementById("minTempInput"),
  maxTempInput: document.getElementById("maxTempInput"),
  applyBoundsBtn: document.getElementById("applyBoundsBtn"),
  ecoModeBtn: document.getElementById("ecoModeBtn"),
  buzzerMuteBtn: document.getElementById("buzzerMuteBtn"),
  commandStatus: document.getElementById("commandStatus"),
  storageSummary: document.getElementById("storageSummary"),
  rulesList: document.getElementById("rulesList"),
  debugToggleBtn: document.getElementById("debugToggleBtn"),
  debugBackdrop: document.getElementById("debugBackdrop"),
  debugDrawer: document.getElementById("debugDrawer"),
  closeDebugBtn: document.getElementById("closeDebugBtn"),
  debugSourceStatus: document.getElementById("debugSourceStatus"),
};

let lastTriggerBtn = null;
let currentState = null;
let contentScale = 1.0;

function applyContentScale(nextScale) {
  contentScale = Math.max(0.65, Number(nextScale.toFixed(2)));
  document.documentElement.style.setProperty("--content-scale", String(contentScale));
  document.body.classList.toggle("wide-scale", contentScale >= 1.35);
  document.body.classList.toggle("extra-wide-scale", contentScale >= 1.85);
  try {
    localStorage.setItem("leafpulse_content_scale", String(contentScale));
  } catch (_) {}
}

function formatTimer(secs) {
  const s = Math.max(0, Math.floor(secs || 0));
  const mm = Math.floor(s / 60);
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function setIcon(kind) {
  if (kind === "attention") {
    el.heroIcon.innerHTML = `
      <svg width="52" height="52" viewBox="0 0 48 48" fill="none">
        <circle cx="24" cy="24" r="22" fill="#FCE8E8"/>
        <path d="M24 14V26" stroke="#9B2C2C" stroke-width="3" stroke-linecap="round"/>
        <circle cx="24" cy="33" r="2.2" fill="#9B2C2C"/>
      </svg>`;
  } else if (kind === "thirsty") {
    el.heroIcon.innerHTML = `
      <svg width="52" height="52" viewBox="0 0 48 48" fill="none">
        <circle cx="24" cy="24" r="22" fill="#FCE8E8"/>
        <path d="M24 12C24 12 33 22 33 28C33 33 29 37 24 37C19 37 15 33 15 28C15 22 24 12 24 12Z" stroke="#9B2C2C" stroke-width="2.6" stroke-linejoin="round"/>
      </svg>`;
  } else {
    el.heroIcon.innerHTML = `
      <svg width="52" height="52" viewBox="0 0 48 48" fill="none">
        <circle cx="24" cy="24" r="22" fill="#E8F0EA"/>
        <path d="M14 33C14 21 22 14 35 13C34 26 27 33 14 33Z" stroke="#1B4332" stroke-width="2.6" stroke-linejoin="round"/>
        <path d="M14 33L25 22" stroke="#1B4332" stroke-width="2.4" stroke-linecap="round"/>
      </svg>`;
  }
}

function setLockIcon(isUnlocked) {
  if (isUnlocked) {
    el.lockBtnIcon.innerHTML = `
      <rect x="4" y="11" width="16" height="10" rx="2.5" stroke="currentColor" stroke-width="2" />
      <path d="M8 11V7.5C8 5.29 9.79 3.5 12 3.5C13.7 3.5 15.15 4.55 15.72 6" stroke="currentColor" stroke-width="2" stroke-linecap="round" />`;
  } else {
    el.lockBtnIcon.innerHTML = `
      <rect x="4" y="11" width="16" height="10" rx="2.5" stroke="currentColor" stroke-width="2" />
      <path d="M8 11V7.5C8 5.29 9.79 3.5 12 3.5C14.21 3.5 16 5.29 16 7.5V11" stroke="currentColor" stroke-width="2" stroke-linecap="round" />`;
  }
}

function closeSystemMenu() {
  el.systemMenu.hidden = true;
  el.systemMenuBtn.setAttribute("aria-expanded", "false");
}

function setActiveSystem(mode) {
  const showHvac = mode === "hvac";
  el.leafguardView.hidden = showHvac;
  el.hvacView.hidden = !showHvac;
  el.systemMenuLabel.textContent = showHvac ? "Central HVAC" : "LeafPulse";
  document.title = showHvac ? "SmartHome - Central HVAC" : "SmartHome - LeafPulse";
  document.querySelectorAll("[data-system]").forEach((btn) => {
    const isSel = btn.dataset.system === mode;
    btn.classList.toggle("is-active", isSel);
    btn.setAttribute("aria-checked", String(isSel));
  });
  closeSystemMenu();
}

function syncBodyScrollLock() {
  const anyOpen = !el.parentDrawer.hidden || !el.debugDrawer.hidden;
  document.body.classList.toggle("drawer-open", anyOpen);
}

function openParentDrawer() {
  lastTriggerBtn = document.activeElement;
  el.drawerBackdrop.hidden = false;
  el.parentDrawer.hidden = false;
  syncBodyScrollLock();
  requestAnimationFrame(() => {
    if (currentState && currentState.role === "parent") {
      el.closeDrawerBtn.focus();
    } else {
      el.pinInput.focus();
    }
  });
}

function closeParentDrawer() {
  el.drawerBackdrop.hidden = true;
  el.parentDrawer.hidden = true;
  syncBodyScrollLock();
  if (lastTriggerBtn && typeof lastTriggerBtn.focus === "function") {
    lastTriggerBtn.focus();
  }
}

function openDebugDrawer() {
  lastTriggerBtn = document.activeElement;
  el.debugBackdrop.hidden = false;
  el.debugDrawer.hidden = false;
  syncBodyScrollLock();
  requestAnimationFrame(() => el.closeDebugBtn.focus());
}

function closeDebugDrawer() {
  el.debugBackdrop.hidden = true;
  el.debugDrawer.hidden = true;
  syncBodyScrollLock();
  if (lastTriggerBtn && typeof lastTriggerBtn.focus === "function") {
    lastTriggerBtn.focus();
  }
}

async function postJson(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || "Request failed");
  }
  return data;
}

function renderDashboard(data) {
  currentState = data;
  const fam = data.family || {};
  const plant = data.plant || {};
  const hvac = data.hvac || {};
  const notes = data.notifications || [];
  const storage = data.storage || {};
  const isParent = data.role === "parent";
  const secsLeft = Number(data.parentSecondsLeft || 0);
  const timerTxt = formatTimer(secsLeft);
  const opMode = data.operatingMode || "emulated";
  const cdLeft = Number(data.kidCooldownLeft || 0);

  // Header lock status
  setLockIcon(isParent);
  el.openParentLabel.textContent = isParent ? `Unlocked ${timerTxt}` : "Settings";

  // LeafPulse Plant Hero & Meters
  const needsAttn = fam.heroState === "attention" || fam.heroState === "thirsty";
  el.heroCard.classList.toggle("is-attention", needsAttn);
  setIcon(fam.heroState);
  el.heroTitle.textContent = fam.heroTitle || "Checking plant";
  el.heroBody.textContent = fam.heroBody || "";
  const badgeMap = {
    happy: "Doing well",
    thirsty: "Needs water",
    attention: "Check wire",
    soaked: "Very wet",
    waiting: "Starting up",
  };
  el.heroBadge.textContent = plant.status === "NO_DATA" ? "N/A" : (badgeMap[fam.heroState] || "Steady");

  if (plant.status === "OK" && plant.moisturePct !== null && plant.moisturePct !== undefined) {
    const pct = Math.max(0, Math.min(100, Math.round(plant.moisturePct)));
    el.soilLabel.textContent = fam.soilLabel || "Healthy";
    el.soilFill.style.width = `${pct}%`;
    el.soilBarRole.setAttribute("aria-valuenow", String(pct));
    el.soilValue.textContent = `${pct}% soil water`;
  } else if (plant.status === "NO_DATA") {
    el.soilLabel.textContent = "N/A";
    el.soilFill.style.width = "0%";
    el.soilBarRole.setAttribute("aria-valuenow", "0");
    el.soilValue.textContent = "N/A (no live packet)";
  } else {
    el.soilLabel.textContent = fam.soilLabel || "Check wire";
    el.soilFill.style.width = "0%";
    el.soilBarRole.setAttribute("aria-valuenow", "0");
    el.soilValue.textContent = "Reading paused until sensor is checked";
  }

  const buz = data.buzzer || {};
  const buzWarn = Boolean(buz.active && !buz.muted && buz.state !== "N/A");
  el.buzzerLabel.classList.toggle("is-warning", buzWarn);
  el.buzzerLabel.closest(".meter-tile")?.classList.toggle("is-warning", buzWarn);
  if (buz.state === "N/A") {
    el.buzzerLabel.textContent = "N/A";
    el.buzzerFill.style.width = "0%";
    el.buzzerBarRole.setAttribute("aria-valuenow", "0");
    el.buzzerValue.textContent = "N/A (no live packet)";
  } else if (buz.muted) {
    el.buzzerLabel.textContent = "Muted";
    el.buzzerFill.style.width = "0%";
    el.buzzerBarRole.setAttribute("aria-valuenow", "0");
    el.buzzerValue.textContent = "Silenced by Home Settings";
  } else if (buz.active) {
    el.buzzerLabel.textContent = "Beeping";
    el.buzzerFill.style.width = "100%";
    el.buzzerBarRole.setAttribute("aria-valuenow", "100");
    el.buzzerValue.textContent = "Sounding once every 60s (moisture out of range)";
  } else {
    el.buzzerLabel.textContent = "Quiet";
    el.buzzerFill.style.width = "15%";
    el.buzzerBarRole.setAttribute("aria-valuenow", "15");
    el.buzzerValue.textContent = "Armed for < 25% or > 95% moisture";
  }

  const pcPct = fam.plantComfortPct;
  if (pcPct === null || pcPct === undefined) {
    el.comfortLabel.classList.remove("is-warning");
    el.comfortLabel.closest(".meter-tile")?.classList.remove("is-warning");
    el.comfortLabel.textContent = fam.plantComfortLabel || "N/A";
    el.comfortFill.style.width = "0%";
    el.comfortBarRole.setAttribute("aria-valuenow", "0");
    el.comfortValue.textContent = fam.plantComfortReason || "N/A (no live packet)";
  } else {
    const pctNum = Math.max(0, Math.min(100, Number(pcPct)));
    const pcWarn = pctNum < 25 || fam.plantComfortLabel === "Stressed";
    el.comfortLabel.classList.toggle("is-warning", pcWarn);
    el.comfortLabel.closest(".meter-tile")?.classList.toggle("is-warning", pcWarn);
    el.comfortLabel.textContent = fam.plantComfortLabel || "Okay";
    el.comfortFill.style.width = `${pctNum}%`;
    el.comfortBarRole.setAttribute("aria-valuenow", String(pctNum));
    const outTempText =
      hvac.tempC !== null && hvac.tempC !== undefined
        ? `Outside: ${Number(hvac.tempC).toFixed(1)} \u00b0C` +
          (hvac.humidity !== null && hvac.humidity !== undefined ? ` (${Math.round(Number(hvac.humidity))}% RH)` : "")
        : "";
    el.comfortValue.textContent = outTempText
      ? `${pctNum}% \u00b7 ${outTempText}`
      : `${pctNum}% \u00b7 ${fam.plantComfortReason || "Steady"}`;
  }

  if (hvac.tempC === null || hvac.tempC === undefined) {
    el.hvacTempFill.style.width = "0%";
  } else {
    const tempC = Number(hvac.tempC);
    const comfortPct = Math.max(5, Math.min(100, Math.round(((tempC - 10) / 25) * 100)));
    el.hvacTempFill.style.width = `${comfortPct}%`;
  }

  // Central HVAC View
  const targetTemp = Number(hvac.targetTempC || 22.0);
  el.targetTempBadge.textContent = `Target: ${targetTemp.toFixed(1)} \u00b0C`;
  el.parentTargetDisplay.textContent = `${targetTemp.toFixed(1)} \u00b0C`;
  el.comfortStatusMsg.textContent = hvac.comfortMessage || "Central HVAC ready.";

  // 2-Button Anti-Spam Lockout for Kids
  const lockedByCooldown = !isParent && cdLeft > 0;
  el.btnFeelCold.disabled = lockedByCooldown;
  el.btnFeelHot.disabled = lockedByCooldown;
  el.cooldownHint.textContent = lockedByCooldown
    ? `Adjusting comfort right now. Wait ${cdLeft}s before asking again.`
    : "";

  const hvacState = hvac.hvacState || "idle";
  const stateLabels = {
    heating: "Heating",
    cooling: "Cooling",
    goal_reached: "Goal reached",
    idle: "Resting",
    offline: "N/A",
  };

  if (hvac.tempC === null || hvac.tempC === undefined) {
    el.hvacHeroCard.classList.remove("is-attention");
    el.hvacHeroTitle.textContent = "Room telemetry: N/A";
    el.hvacHeroBody.textContent = "Real Hardware mode is waiting for Zone 2 sensor packets.";
    el.hvacHeroBadge.textContent = "N/A";
    el.hvacTempPill.textContent = "N/A";
    el.hvacTempReadout.textContent = "N/A (offline)";
  } else {
    const tC = Number(hvac.tempC);
    el.hvacHeroCard.classList.remove("is-attention");
    el.hvacHeroTitle.textContent = `Room is ${tC.toFixed(1)} \u00b0C (${fam.comfortLabel})`;
    el.hvacHeroBody.textContent = `Target is ${targetTemp.toFixed(1)} \u00b0C. ${hvac.occupied ? "Room occupied." : "Room vacant (Eco)."}`;
    el.hvacHeroBadge.textContent = stateLabels[hvacState] || fam.comfortLabel;
    el.hvacTempPill.textContent = fam.comfortLabel;
    const humSuffix = hvac.humidity !== null && hvac.humidity !== undefined ? ` \u00b7 ${Number(hvac.humidity).toFixed(0)}% RH` : "";
    el.hvacTempReadout.textContent = `${tC.toFixed(1)} \u00b0C${humSuffix}`;
  }

  // Red & Blue LED Telemetry Mirrors
  const redPct = Math.max(0, Math.min(100, Number(hvac.redLedPct || 0)));
  const bluePct = Math.max(0, Math.min(100, Number(hvac.blueLedPct || 0)));

  el.redLedPill.textContent = `${redPct}%`;
  el.redLedFill.style.width = `${redPct}%`;
  el.redLedText.textContent = redPct > 0 ? `Heating at ${redPct}% intensity` : (hvacState === "goal_reached" ? "Goal reached (off)" : "Heating resting");
  document.querySelector(".led-red").classList.toggle("is-lit", redPct > 0);

  el.blueLedPill.textContent = `${bluePct}%`;
  el.blueLedFill.style.width = `${bluePct}%`;
  el.blueLedText.textContent = bluePct > 0 ? `Cooling fan at ${bluePct}% intensity` : (hvacState === "goal_reached" ? "Goal reached (off)" : "Cooling resting");
  document.querySelector(".led-blue").classList.toggle("is-lit", bluePct > 0);

  const heatOn = Boolean(hvac.heatOn);
  el.hvacLockedBox.hidden = isParent;
  el.hvacUnlockedBox.hidden = !isParent;
  el.hvacLockTimer.textContent = isParent ? `Unlocked ${timerTxt}` : "Locked (5-min PIN)";
  el.hvacUnlockBadge.textContent = `Unlocked ${timerTxt}`;

  // Freshness & Quiet Care Notes
  const modeDisplay = {
    real: "Mode 1: Real Hardware",
    emulated: "Mode 2: Emulated HVAC",
    static_mock: "Mode 3: Static Mock",
  };
  let friendlyTs = "N/A";
  if (plant.timestamp && plant.timestamp !== "Waiting" && plant.timestamp !== "N/A") {
    const parts = plant.timestamp.split(" ");
    const clock = parts.length > 1 ? parts[1] : parts[0];
    const [hhStr, mmStr] = clock.split(":");
    const hh = parseInt(hhStr, 10);
    if (!Number.isNaN(hh) && mmStr) {
      const ampm = hh >= 12 ? "PM" : "AM";
      const h12 = hh % 12 || 12;
      friendlyTs = `Updated ${h12}:${mmStr} ${ampm}`;
    } else {
      friendlyTs = `Updated ${clock}`;
    }
  }
  el.freshnessText.textContent = `${friendlyTs} \u00b7 ${modeDisplay[opMode] || "Emulated"}`;

  el.notesList.innerHTML = "";
  if (notes.length === 0) {
    const p = document.createElement("p");
    p.className = "note-item";
    p.textContent = fam.quietNote || "Everything looks steady. No extra chores needed right now.";
    el.notesList.appendChild(p);
  } else {
    for (const note of notes) {
      const div = document.createElement("div");
      div.className = "note-item is-warning";
      const strong = document.createElement("strong");
      strong.textContent = note.title;
      const span = document.createElement("span");
      span.textContent = `${note.message} ${note.action}`;
      div.appendChild(strong);
      div.appendChild(span);
      el.notesList.appendChild(div);
    }
  }

  // Settings Drawer Sync
  el.pinForm.hidden = isParent;
  el.unlockedPanel.hidden = !isParent;
  el.sessionTimerCaption.textContent = isParent ? `Session auto-locks in ${timerTxt}` : "Locked";

  const nowTempTxt = hvac.tempC !== null && hvac.tempC !== undefined ? `${Number(hvac.tempC).toFixed(1)} \u00b0C` : "-- \u00b0C";
  const humDrawerTxt = hvac.humidity !== null && hvac.humidity !== undefined ? ` (${Number(hvac.humidity).toFixed(0)}% RH)` : "";
  el.drawerNowTemp.textContent = `${nowTempTxt}${humDrawerTxt}`;
  el.drawerTargetTemp.textContent = `${targetTemp.toFixed(1)} \u00b0C`;
  if (document.activeElement !== el.thermoSlider) {
    el.thermoSlider.value = String(targetTemp);
  }
  if (document.activeElement !== el.minTempInput && hvac.minTempC !== undefined) {
    el.minTempInput.value = String(Number(hvac.minTempC).toFixed(1));
  }
  if (document.activeElement !== el.maxTempInput && hvac.maxTempC !== undefined) {
    el.maxTempInput.value = String(Number(hvac.maxTempC).toFixed(1));
  }
  el.autoResumeBtn.classList.toggle("is-active", !hvac.manualMode && !hvac.ecoMode);

  const ecoOn = Boolean(hvac.ecoMode);
  el.ecoModeBtn.setAttribute("aria-pressed", String(ecoOn));
  el.ecoModeBtn.classList.toggle("is-active", ecoOn);
  el.ecoModeBtn.textContent = ecoOn ? "On" : "Off";

  const buzMuted = Boolean(buz.muted);
  el.buzzerMuteBtn.setAttribute("aria-pressed", String(buzMuted));
  el.buzzerMuteBtn.textContent = buzMuted ? "Muted" : "Armed";

  document.querySelectorAll("[data-cloud]").forEach((btn) => {
    const isAct = btn.dataset.cloud === data.cloudMode;
    btn.classList.toggle("is-active", isAct);
    btn.setAttribute("aria-pressed", String(isAct));
  });

  if (storage.rawCount) {
    el.storageSummary.textContent = `Edge deadband saved ${storage.storedCount} key rollups from ${storage.rawCount} raw readings (${storage.reductionPct}% less traffic).`;
  }

  // Debug Side Panel Sync
  document.querySelectorAll("[data-opmode]").forEach((btn) => {
    const isAct = btn.dataset.opmode === opMode;
    btn.classList.toggle("is-active", isAct);
    btn.setAttribute("aria-pressed", String(isAct));
  });
  const activePlantSc = data.plantScenario || "live_csv";
  document.querySelectorAll("[data-plant-sc]").forEach((btn) => {
    btn.classList.toggle("is-active", opMode !== "real" && btn.dataset.plantSc === activePlantSc);
  });
  const activeHvacSc = data.hvacScenario || "normal";
  document.querySelectorAll("[data-hvac-sc]").forEach((btn) => {
    btn.classList.toggle("is-active", opMode !== "real" && btn.dataset.hvacSc === activeHvacSc);
  });
  const activeZ2Mode = hvac.manualMode ? "manual" : "auto";
  document.querySelectorAll("[data-z2-mode]").forEach((btn) => {
    const isAct = btn.dataset.z2Mode === activeZ2Mode;
    btn.classList.toggle("is-active", isAct);
    btn.setAttribute("aria-pressed", String(isAct));
  });
  el.debugSourceStatus.textContent = `${modeDisplay[opMode] || opMode} | Z2: ${activeZ2Mode.toUpperCase()} | Plant: ${activePlantSc} | Climate: ${activeHvacSc}`;
}

async function loadNotificationsDrawer() {
  try {
    const res = await fetch("/api/notifications", { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    el.rulesList.innerHTML = "";
    for (const rule of data.rules || []) {
      const li = document.createElement("li");
      li.textContent = `${rule.title}: ${rule.active ? "Active now" : "Quiet"} (${rule.threshold_desc})`;
      el.rulesList.appendChild(li);
    }
  } catch (_) {}
}

async function refreshLive() {
  try {
    const res = await fetch("/api/live", { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    renderDashboard(data);
    if (data.role === "parent" && !el.parentDrawer.hidden) {
      loadNotificationsDrawer();
    }
  } catch (_) {}
}

// Custom System Menu
el.systemMenuBtn.addEventListener("click", () => {
  const nextOpen = el.systemMenu.hidden;
  el.systemMenu.hidden = !nextOpen;
  el.systemMenuBtn.setAttribute("aria-expanded", String(nextOpen));
});

document.querySelectorAll("[data-system]").forEach((btn) => {
  btn.addEventListener("click", () => {
    setActiveSystem(btn.dataset.system);
  });
});

document.addEventListener("click", (ev) => {
  if (!el.systemMenuWrap.contains(ev.target) && !el.systemMenu.hidden) {
    closeSystemMenu();
  }
});

// Indefinite Reading Scale (Header stays fixed)
el.fontIncBtn.addEventListener("click", () => applyContentScale(contentScale + 0.12));
el.fontDecBtn.addEventListener("click", () => applyContentScale(contentScale - 0.12));

// 2-Button Smart Relative Comfort + Cooldown
document.querySelectorAll("[data-feeling]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    try {
      const res = await postJson("/api/hvac/nudge", { feeling: btn.dataset.feeling });
      if (res.comfortMessage) {
        el.comfortStatusMsg.textContent = res.comfortMessage;
      }
      await refreshLive();
    } catch (err) {
      el.comfortStatusMsg.textContent = err.message;
    }
  });
});

// Parent Target Stepper (5-min escalated)
el.targetDownBtn.addEventListener("click", async () => {
  const cur = Number((currentState && currentState.hvac && currentState.hvac.targetTempC) || 22.0);
  await postJson("/api/command", { targetTempC: cur - 1.0 });
  await refreshLive();
});

el.targetUpBtn.addEventListener("click", async () => {
  const cur = Number((currentState && currentState.hvac && currentState.hvac.targetTempC) || 22.0);
  await postJson("/api/command", { targetTempC: cur + 1.0 });
  await refreshLive();
});

// Settings & Debug Drawers
el.openParentBtn.addEventListener("click", openParentDrawer);
el.hvacUnlockBtn.addEventListener("click", openParentDrawer);
el.openFullSettingsBtn.addEventListener("click", openParentDrawer);
el.closeDrawerBtn.addEventListener("click", closeParentDrawer);
el.drawerBackdrop.addEventListener("click", closeParentDrawer);

el.debugToggleBtn.addEventListener("click", openDebugDrawer);
el.closeDebugBtn.addEventListener("click", closeDebugDrawer);
el.debugBackdrop.addEventListener("click", closeDebugDrawer);

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    closeSystemMenu();
    if (!el.parentDrawer.hidden) closeParentDrawer();
    if (!el.debugDrawer.hidden) closeDebugDrawer();
  }
});

el.pinForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const pinVal = el.pinInput.value.trim();
  if (!pinVal) {
    el.pinFeedback.textContent = "Please enter the 4-digit PIN.";
    return;
  }
  el.pinFeedback.textContent = "";
  try {
    await postJson("/api/role", { role: "parent", pin: pinVal });
    el.pinInput.value = "";
    await refreshLive();
    await loadNotificationsDrawer();
  } catch (err) {
    el.pinFeedback.textContent = err.message;
  }
});

el.lockBtn.addEventListener("click", async () => {
  await postJson("/api/role", { role: "child" });
  el.commandStatus.textContent = "";
  await refreshLive();
});

el.autoResumeBtn.addEventListener("click", async () => {
  try {
    await postJson("/api/command", { mode: "auto" });
    el.commandStatus.textContent = "Auto HVAC resumed.";
    await refreshLive();
  } catch (err) {
    el.commandStatus.textContent = err.message;
  }
});

let thermoTimer = null;
el.thermoSlider.addEventListener("input", () => {
  const val = Number(el.thermoSlider.value);
  el.drawerTargetTemp.textContent = `${val.toFixed(1)} \u00b0C`;
  clearTimeout(thermoTimer);
  thermoTimer = setTimeout(async () => {
    try {
      await postJson("/api/command", { targetTempC: val });
      el.commandStatus.textContent = `Thermometer target set to ${val.toFixed(1)} \u00b0C.`;
      await refreshLive();
    } catch (err) {
      el.commandStatus.textContent = err.message;
    }
  }, 180);
});

el.applyBoundsBtn.addEventListener("click", async () => {
  const minTempC = Number(el.minTempInput.value);
  const maxTempC = Number(el.maxTempInput.value);
  try {
    await postJson("/api/command", { minTempC, maxTempC });
    el.commandStatus.textContent = `Comfort range set: ${minTempC.toFixed(1)} \u00b0C to ${maxTempC.toFixed(1)} \u00b0C.`;
    await refreshLive();
  } catch (err) {
    el.commandStatus.textContent = err.message;
  }
});

el.ecoModeBtn.addEventListener("click", async () => {
  const nextEco = !(currentState && currentState.hvac && currentState.hvac.ecoMode);
  try {
    await postJson("/api/command", { ecoMode: nextEco });
    el.commandStatus.textContent = nextEco ? "Eco Mode enabled (17–27 °C)." : "Normal Auto comfort resumed.";
    await refreshLive();
  } catch (err) {
    el.commandStatus.textContent = err.message;
  }
});

el.buzzerMuteBtn.addEventListener("click", async () => {
  const nextMute = !(currentState && currentState.buzzer && currentState.buzzer.muted);
  try {
    await postJson("/api/buzzer", { muted: nextMute });
    el.commandStatus.textContent = nextMute ? "Backup buzzer muted." : "Backup buzzer armed.";
    await refreshLive();
  } catch (err) {
    el.commandStatus.textContent = err.message;
  }
});

document.querySelectorAll("[data-cloud]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    try {
      await postJson("/api/cloud-mode", { cloudMode: btn.dataset.cloud });
      await refreshLive();
    } catch (_) {}
  });
});

document.querySelectorAll("[data-opmode]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    await postJson("/api/debug/mode", { operatingMode: btn.dataset.opmode });
    await refreshLive();
  });
});

document.querySelectorAll("[data-plant-sc]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    await postJson("/api/debug/scenario", { domain: "plant", scenario: btn.dataset.plantSc });
    await refreshLive();
  });
});

document.querySelectorAll("[data-z2-mode]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const nextMode = btn.dataset.z2Mode;
    await postJson("/api/debug/zone2-mode", { mode: nextMode });
    if (el.commandStatus) {
      el.commandStatus.textContent = nextMode === "manual"
        ? "Zone 2 set to MANUAL (cloud override)."
        : "Zone 2 set to AUTO (IR + room temp).";
    }
    await refreshLive();
  });
});

document.querySelectorAll("[data-hvac-sc]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    await postJson("/api/debug/scenario", { domain: "hvac", scenario: btn.dataset.hvacSc });
    await refreshLive();
  });
});

try {
  const savedScale = parseFloat(localStorage.getItem("leafpulse_content_scale"));
  if (!Number.isNaN(savedScale) && savedScale >= 0.65) {
    applyContentScale(savedScale);
  }
} catch (_) {}

refreshLive();
setInterval(refreshLive, 1200);
