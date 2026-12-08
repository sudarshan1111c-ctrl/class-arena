(() => {
  const cfg = window.ARENA_VOTING_CONFIG;
  if (!cfg) return;

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const criteriaKeys = cfg.criteria.map(([k]) => k);
  const ratings = {};
  const memberToTeam = {};
  const teamEnabled = {};

  // Initialize local ratings state and team voting flags from backend
  cfg.teams.forEach((team) => {
    teamEnabled[team.id] = Boolean(team.voting_enabled);
    team.members.forEach((member) => {
      memberToTeam[member.id] = team.id;
      const existing = cfg.initialRatings[String(member.id)] || cfg.initialRatings[member.id] || {};
      ratings[member.id] = {};
      criteriaKeys.forEach((k) => {
        ratings[member.id][k] = existing[k] ?? null;
      });
    });
  });

  function isTeamEditable(teamId) {
    return Boolean(cfg.isEditable && teamEnabled[teamId]);
  }

  function buildEditableRatingsPayload() {
    const payload = {};
    cfg.teams.forEach((team) => {
      if (!isTeamEditable(team.id)) return;
      team.members.forEach((member) => {
        payload[member.id] = ratings[member.id];
      });
    });
    return payload;
  }

  const ratedMembersEl = document.getElementById("rated-members-count");
  const ratedCriteriaEl = document.getElementById("rated-criteria-count");
  const progressFillEl = document.getElementById("progress-fill");
  const saveStatusEl = document.getElementById("save-status-text");

  function isMemberComplete(memberId) {
    const r = ratings[memberId];
    return r && criteriaKeys.every((k) => Number.isInteger(r[k]) && r[k] >= 1 && r[k] <= 5);
  }

  function updateProgressUI() {
    let totalMembers = 0;
    let completedMembers = 0;
    let ratedCriteria = 0;

    cfg.teams.forEach((team) => {
      let teamDone = 0;
      team.members.forEach((member) => {
        totalMembers += 1;
        const r = ratings[member.id];
        let memberCriteria = 0;
        criteriaKeys.forEach((k) => {
          if (r[k] >= 1 && r[k] <= 5) {
            ratedCriteria += 1;
            memberCriteria += 1;
          }
        });
        const card = document.querySelector(`[data-member-card="${member.id}"]`);
        const badge = document.querySelector(`[data-member-badge="${member.id}"]`);
        if (memberCriteria === criteriaKeys.length) {
          completedMembers += 1;
          teamDone += 1;
          card?.classList.add("completed");
          if (badge) {
            badge.textContent = "Rated 5/5";
            badge.className = "status-pill status-open";
          }
        } else {
          card?.classList.remove("completed");
          if (badge) {
            badge.textContent = `${memberCriteria}/5 criteria`;
            badge.className = "status-pill";
          }
        }
      });

      const tabCounter = document.querySelector(`[data-team-count="${team.id}"]`);
      if (tabCounter) {
        tabCounter.textContent = `${teamDone}/${team.members.length}`;
      }
      const overviewCount = document.querySelector(`[data-overview-count="${team.id}"]`);
      if (overviewCount) {
        overviewCount.textContent = `${teamDone}/${team.members.length} rated`;
      }
    });

    if (ratedMembersEl) ratedMembersEl.textContent = String(completedMembers);
    if (ratedCriteriaEl) ratedCriteriaEl.textContent = String(ratedCriteria);
    if (progressFillEl) {
      const pct = totalMembers ? (completedMembers / totalMembers) * 100 : 0;
      progressFillEl.style.width = `${pct}%`;
    }
    return { completedMembers, totalMembers };
  }

  function applyTeamLockUI(teamId) {
    const open = isTeamEditable(teamId);

    const overviewCard = document.querySelector(`[data-overview-card="${teamId}"]`);
    const overviewPill = document.querySelector(`[data-overview-pill="${teamId}"]`);
    const rateBtn = document.querySelector(`[data-rate-team-btn="${teamId}"]`);
    if (overviewCard) {
      overviewCard.classList.toggle("is-open", open);
      overviewCard.classList.toggle("is-closed", !open);
    }
    if (overviewPill) {
      overviewPill.className = `status-pill ${open ? "status-open" : "status-closed"}`;
      overviewPill.innerHTML = open
        ? `<span class="status-dot"></span><span data-overview-status-text="${teamId}">Voting Open</span>`
        : `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect><path d="M7 11V7a5 5 0 0 1 10 0v4"></path></svg><span data-overview-status-text="${teamId}">Voting Closed</span>`;
    }
    if (rateBtn) {
      rateBtn.disabled = !open;
      rateBtn.className = `btn btn-sm ${open ? "btn-primary" : "btn-glass"}`;
      rateBtn.textContent = open ? "Rate Team" : "Voting Not Active";
    }

    const tabLock = document.querySelector(`[data-tab-lock="${teamId}"]`);
    if (tabLock) tabLock.textContent = open ? "" : "🔒";

    const section = document.querySelector(`[data-team-section="${teamId}"]`);
    const sectionPill = document.querySelector(`[data-section-pill="${teamId}"]`);
    const lockedBanner = document.querySelector(`[data-team-locked-banner="${teamId}"]`);
    if (section) section.classList.toggle("team-locked", !open);
    if (sectionPill) {
      sectionPill.className = `status-pill ${open ? "status-open" : "status-closed"}`;
      sectionPill.textContent = open ? "Voting Open" : "Voting Closed";
    }
    if (lockedBanner) {
      lockedBanner.style.display = open ? "none" : "";
    }

    document.querySelectorAll(`[data-team-star="${teamId}"]`).forEach((btn) => {
      btn.disabled = !open;
    });
  }

  function paintStars(row, value, hoverVal = 0) {
    const buttons = row.querySelectorAll(".star-btn");
    buttons.forEach((btn) => {
      const s = Number(btn.dataset.star);
      btn.classList.toggle("active", Boolean(value && s <= value));
      btn.classList.toggle("hovered", Boolean(hoverVal && s <= hoverVal));
    });
    const readout = row.querySelector("[data-readout]");
    if (readout) {
      readout.textContent = value ? `${value}/5` : "—/5";
    }
  }

  // Bind star rating events
  document.querySelectorAll(".criterion-row").forEach((row) => {
    const memberId = Number(row.dataset.memberId);
    const teamId = memberToTeam[memberId];
    const criterion = row.dataset.criterion;
    const buttons = row.querySelectorAll(".star-btn");

    buttons.forEach((btn) => {
      const starVal = Number(btn.dataset.star);

      btn.addEventListener("mouseenter", () => {
        if (!isTeamEditable(teamId)) return;
        paintStars(row, ratings[memberId][criterion], starVal);
      });

      btn.addEventListener("mouseleave", () => {
        if (!isTeamEditable(teamId)) return;
        paintStars(row, ratings[memberId][criterion], 0);
      });

      btn.addEventListener("click", () => {
        if (!isTeamEditable(teamId)) return;
        ratings[memberId][criterion] = starVal;
        paintStars(row, starVal, 0);
        updateProgressUI();
        scheduleAutoDraftSave();
      });
    });
  });

  // Team tabs, overview cards & navigation
  function showTeamFilter(filter) {
    document.querySelectorAll(".team-tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.teamFilter === String(filter));
    });
    document.querySelectorAll(".team-voting-section").forEach((sec) => {
      if (filter === "all") {
        sec.style.display = "";
      } else {
        sec.style.display = sec.dataset.teamSection === String(filter) ? "" : "none";
      }
    });
  }

  document.querySelectorAll(".team-tab").forEach((tab) => {
    tab.addEventListener("click", () => showTeamFilter(tab.dataset.teamFilter));
  });

  document.querySelectorAll("[data-rate-team-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const teamId = btn.dataset.rateTeamBtn;
      if (!isTeamEditable(Number(teamId))) return;
      showTeamFilter(teamId);
      const sec = document.querySelector(`[data-team-section="${teamId}"]`);
      sec?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

  document.querySelectorAll("[data-jump-team]").forEach((btn) => {
    btn.addEventListener("click", () => {
      showTeamFilter(btn.dataset.jumpTeam);
      window.scrollTo({ top: 120, behavior: "smooth" });
    });
  });

  // Draft auto-save + manual save
  let draftTimer = null;
  function scheduleAutoDraftSave() {
    if (!cfg.isEditable) return;
    if (saveStatusEl) saveStatusEl.textContent = "Unsaved changes — saving draft...";
    clearTimeout(draftTimer);
    draftTimer = setTimeout(() => saveDraft(true), 900);
  }

  async function saveDraft(silent = false) {
    if (!cfg.isEditable) return;
    const payload = buildEditableRatingsPayload();
    if (Object.keys(payload).length === 0) {
      if (saveStatusEl && !silent) {
        saveStatusEl.textContent = "No teams are currently open for voting.";
      }
      return false;
    }
    try {
      const res = await fetch(cfg.draftUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({ ratings: payload }),
      });
      const data = await res.json();
      if (!res.ok) {
        if (saveStatusEl) saveStatusEl.textContent = data.error || "Could not save draft.";
        return false;
      }
      const timeStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      if (saveStatusEl) {
        saveStatusEl.textContent = silent
          ? `Draft auto-saved at ${timeStr}`
          : `Draft saved at ${timeStr}`;
      }
      return true;
    } catch (err) {
      if (saveStatusEl) saveStatusEl.textContent = "Network error while saving draft.";
      return false;
    }
  }

  document.getElementById("save-draft-btn")?.addEventListener("click", () => saveDraft(false));

  // Review Modal
  const reviewModal = document.getElementById("review-modal");
  const reviewBody = document.getElementById("review-summary-body");
  const confirmSubmitBtn = document.getElementById("modal-confirm-submit-btn");

  function openReviewModal() {
    if (!reviewModal || !reviewBody) return;
    const { completedMembers, totalMembers } = updateProgressUI();
    const incomplete = [];

    let html = `
      <div class="flash ${completedMembers === totalMembers ? "flash-success" : "flash-warning"}">
        <span><strong>${completedMembers} / ${totalMembers}</strong> presenters fully rated across all 5 criteria.</span>
      </div>
    `;

    cfg.teams.forEach((team) => {
      const open = isTeamEditable(team.id);
      html += `<div class="glass-card card-pad" style="padding:1rem;">`;
      html += `<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.5rem;">
        <span style="font-weight:700; color:var(--gold-soft);">#${team.presentation_order} ${team.name}</span>
        <span class="status-pill ${open ? "status-open" : "status-closed"}" style="font-size:0.68rem;">${open ? "Voting Open" : "Voting Closed"}</span>
      </div>`;
      html += `<div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(220px, 1fr)); gap:0.5rem;">`;
      team.members.forEach((member) => {
        const done = isMemberComplete(member.id);
        const r = ratings[member.id];
        const avg = done
          ? (criteriaKeys.reduce((acc, k) => acc + r[k], 0) / criteriaKeys.length).toFixed(2)
          : "Incomplete";
        if (!done) incomplete.push({ teamId: team.id, name: member.name });
        html += `
          <div ${!done ? `data-jump-member="${member.id}" data-jump-team-id="${team.id}" role="button" tabindex="0" title="Click to jump to ${member.name}"` : ""} style="display:flex; justify-content:space-between; align-items:center; padding:0.45rem 0.65rem; border-radius:8px; background:rgba(255,255,255,0.04); border:1px solid ${done ? "rgba(16,185,129,0.3)" : "rgba(239,68,68,0.55)"}; font-size:0.84rem; ${!done ? "cursor:pointer;" : ""}">
            <span>${member.name}</span>
            <span class="font-mono" style="color:${done ? "#6ee7b7" : "#fca5a5"};">${done ? avg + "/5" : "Missing →"}</span>
          </div>
        `;
      });
      html += `</div></div>`;
    });

    reviewBody.innerHTML = html;
    reviewBody.querySelectorAll("[data-jump-member]").forEach((el) => {
      el.addEventListener("click", () => {
        const teamId = el.dataset.jumpTeamId;
        const memberId = el.dataset.jumpMember;
        closeReviewModal();
        showTeamFilter(teamId);
        const card = document.querySelector(`[data-member-card="${memberId}"]`);
        card?.scrollIntoView({ behavior: "smooth", block: "center" });
      });
    });
    if (confirmSubmitBtn) {
      confirmSubmitBtn.disabled = incomplete.length > 0;
      confirmSubmitBtn.textContent =
        incomplete.length > 0
          ? `Rate ${incomplete.length} Remaining Member(s) First`
          : "Confirm & Lock Ballot";
    }
    reviewModal.classList.add("open");
    reviewModal.setAttribute("aria-hidden", "false");
  }

  function closeReviewModal() {
    reviewModal?.classList.remove("open");
    reviewModal?.setAttribute("aria-hidden", "true");
  }

  document.getElementById("review-ballot-btn")?.addEventListener("click", openReviewModal);
  document.getElementById("submit-ballot-btn")?.addEventListener("click", openReviewModal);
  document.getElementById("close-review-modal")?.addEventListener("click", closeReviewModal);
  document.getElementById("modal-cancel-btn")?.addEventListener("click", closeReviewModal);

  confirmSubmitBtn?.addEventListener("click", async () => {
    confirmSubmitBtn.disabled = true;
    confirmSubmitBtn.textContent = "Submitting Ballot...";
    try {
      const res = await fetch(cfg.submitUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({ ratings: buildEditableRatingsPayload() }),
      });
      const data = await res.json();
      if (!res.ok) {
        alert(data.error || "Unable to submit ballot.");
        confirmSubmitBtn.disabled = false;
        confirmSubmitBtn.textContent = "Confirm & Lock Ballot";
        return;
      }
      window.location.reload();
    } catch (err) {
      alert("Network error submitting ballot. Please try again.");
      confirmSubmitBtn.disabled = false;
      confirmSubmitBtn.textContent = "Confirm & Lock Ballot";
    }
  });

  // Live poll team voting toggles so audience sees open/closed changes without manual refresh
  if (cfg.votingStatusUrl) {
    setInterval(async () => {
      try {
        const res = await fetch(cfg.votingStatusUrl);
        if (!res.ok) return;
        const data = await res.json();
        if (Array.isArray(data.teams)) {
          data.teams.forEach((t) => {
            const nextVal = Boolean(t.voting_enabled);
            if (teamEnabled[t.id] !== nextVal) {
              teamEnabled[t.id] = nextVal;
              applyTeamLockUI(t.id);
            }
          });
        }
      } catch (e) {}
    }, 4000);
  }

  updateProgressUI();
})();
