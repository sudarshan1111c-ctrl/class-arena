(() => {
  const cfg = window.ARENA_WINNER_CONFIG;
  if (!cfg) return;

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const prePanel = document.getElementById("pre-reveal-panel");
  const countdownPanel = document.getElementById("countdown-panel");
  const countdownNum = document.getElementById("countdown-number");
  const championPanel = document.getElementById("champion-panel");
  const winnersContainer = document.getElementById("winners-container");
  const spotlightBeam = document.getElementById("spotlight-beam");
  const canvas = document.getElementById("confetti-canvas");

  let confettiRunning = false;

  function escapeHtml(str) {
    return String(str ?? "").replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[m]));
  }

  function renderWinners(winners, hasTie) {
    if (!winnersContainer || !winners || !winners.length) return;
    let html = "";
    if (hasTie) {
      html += `<div style="color:#c4b5fd; font-weight:700; letter-spacing:0.12em; text-transform:uppercase; margin-bottom:0.5rem;">Official Co-Champions (Tie for 1st Place)</div>`;
    }
    winners.forEach((w) => {
      html += `
        <div style="margin-bottom:2rem;">
          <h1 class="gradient-text-gold" style="font-size:clamp(2.5rem, 6vw, 4.5rem); line-height:1.05;">${escapeHtml(w.name)}</h1>
          <p style="font-size:1.25rem; color:#e2e8f0; margin:0.6rem 0 0;">${escapeHtml(w.topic)}</p>
          <div style="display:inline-flex; gap:1.5rem; margin-top:1.15rem; padding:0.75rem 1.5rem; border-radius:999px; background:rgba(255,255,255,0.05); border:1px solid var(--border-gold);">
            <span>Final Score: <strong class="font-mono gradient-text-gold">${Number(w.team_average).toFixed(2)} / 5.00</strong></span>
            <span>Percentage: <strong class="font-mono" style="color:#c4b5fd;">${Number(w.team_percentage).toFixed(2)}%</strong></span>
          </div>
          <div class="grid-3" style="margin-top:1.75rem; text-align:left;">
            ${w.members.map((m) => `
              <div class="glass-card card-pad" style="padding:1rem 1.15rem; border-color:rgba(250,204,21,0.35); background:rgba(255,255,255,0.04);">
                <div style="display:flex; align-items:center; gap:0.65rem;">
                  <span class="member-num">${m.member_slot}</span>
                  <div>
                    <div style="font-weight:700; color:#fff; font-size:1.02rem;">${escapeHtml(m.name)}</div>
                    <div style="font-size:0.8rem; color:var(--gold-soft); font-family:'JetBrains Mono',monospace;">${Number(m.member_average).toFixed(2)} / 5.00</div>
                  </div>
                </div>
              </div>
            `).join("")}
          </div>
        </div>
      `;
    });
    winnersContainer.innerHTML = html;
  }

  function startConfetti() {
    if (!canvas || confettiRunning) return;
    confettiRunning = true;
    const ctx = canvas.getContext("2d");
    const resize = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
    };
    resize();
    window.addEventListener("resize", resize);

    const colors = ["#facc15", "#d4af37", "#fde68a", "#a855f7", "#7c3aed", "#ffffff"];
    const pieces = Array.from({ length: 160 }, () => ({
      x: Math.random() * canvas.width,
      y: Math.random() * -canvas.height,
      w: 6 + Math.random() * 8,
      h: 8 + Math.random() * 10,
      vx: (Math.random() - 0.5) * 2.8,
      vy: 2.2 + Math.random() * 4.2,
      rot: Math.random() * Math.PI * 2,
      vr: (Math.random() - 0.5) * 0.14,
      color: colors[Math.floor(Math.random() * colors.length)],
    }));

    const endAt = performance.now() + 14000;
    function frame(now) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      pieces.forEach((p) => {
        p.x += p.vx;
        p.y += p.vy;
        p.rot += p.vr;
        if (p.y > canvas.height + 20 && now < endAt - 3000) {
          p.y = -15;
          p.x = Math.random() * canvas.width;
        }
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.rot);
        ctx.fillStyle = p.color;
        ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
        ctx.restore();
      });
      if (now < endAt) {
        requestAnimationFrame(frame);
      } else {
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        confettiRunning = false;
      }
    }
    requestAnimationFrame(frame);
  }

  function playCinematicReveal() {
    document.body.style.transition = "background-color 0.8s ease";
    if (prePanel) prePanel.style.display = "none";
    if (championPanel) championPanel.style.display = "none";
    if (spotlightBeam) spotlightBeam.classList.remove("active");
    if (countdownPanel) countdownPanel.style.display = "block";

    let count = 5;
    if (countdownNum) countdownNum.textContent = String(count);

    const timer = setInterval(() => {
      count -= 1;
      if (count >= 1) {
        if (countdownNum) countdownNum.textContent = String(count);
      } else {
        clearInterval(timer);
        if (countdownPanel) countdownPanel.style.display = "none";
        if (spotlightBeam) spotlightBeam.classList.add("active");
        if (championPanel) {
          championPanel.style.display = "block";
          championPanel.style.animation = "fadeUp 0.9s cubic-bezier(0.22, 1, 0.36, 1)";
        }
        startConfetti();
      }
    }, 1000);
  }

  const revealBtn = document.getElementById("reveal-winner-btn");
  revealBtn?.addEventListener("click", async () => {
    revealBtn.disabled = true;
    revealBtn.textContent = "Launching Reveal...";
    try {
      const res = await fetch(cfg.announceUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({}),
      });
      const data = await res.json();
      if (!res.ok) {
        alert(data.error || "Unable to trigger reveal.");
        revealBtn.disabled = false;
        revealBtn.textContent = "Reveal Winner";
        return;
      }
      cfg.isRevealed = true;
      renderWinners(data.winners, data.has_tie_for_first);
      playCinematicReveal();
    } catch (err) {
      alert("Network error triggering winner reveal.");
      revealBtn.disabled = false;
      revealBtn.textContent = "Reveal Winner";
    }
  });

  document.getElementById("replay-reveal-btn")?.addEventListener("click", () => {
    playCinematicReveal();
  });

  document.getElementById("winner-fullscreen-btn")?.addEventListener("click", () => {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen?.();
      document.body.classList.add("projector-mode");
    } else {
      document.exitFullscreen?.();
      document.body.classList.remove("projector-mode");
    }
  });

  // If already revealed on load, start confetti celebration
  if (cfg.isRevealed) {
    startConfetti();
  } else {
    // Poll for official reveal on projector screens
    const poll = setInterval(async () => {
      try {
        const res = await fetch(cfg.statusUrl);
        if (!res.ok) return;
        const data = await res.json();
        if (data.winner_announced && data.winners) {
          clearInterval(poll);
          cfg.isRevealed = true;
          renderWinners(data.winners, data.has_tie_for_first);
          playCinematicReveal();
        }
      } catch (e) {}
    }, 2500);
  }
})();
