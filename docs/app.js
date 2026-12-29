(() => {
  "use strict";

  const REPO = "arko252007-dot/USB-Display";
  const RELEASE_API = `https://api.github.com/repos/${REPO}/releases/latest`;
  const REPO_API = `https://api.github.com/repos/${REPO}`;
  const FALLBACK_RELEASE_URL = `https://github.com/${REPO}/releases/latest`;

  const state = {
    tag: "v1.0.1",
    ver: "1.0.1",
    tarballName: "USB-Display-v1.0.1.tar.gz",
    activeTab: "tar",
    currentStep: 0,
  };

  let loco = null;
  let locoTickerFn = null;
  let heroDragTl = null;
  let cableTween = null;
  let storySt = null;

  const STORY_STEPS = [
    {
      usbText: "USB OFF",
      linked: false,
      progress: "25%",
    },
    {
      usbText: "USB OFF",
      linked: false,
      progress: "50%",
    },
    {
      usbText: "USB ON",
      linked: true,
      progress: "75%",
    },
    {
      usbText: "USB ON",
      linked: true,
      progress: "100%",
    },
  ];

  function el(id) {
    return document.getElementById(id);
  }

  function formatSize(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return "";
    if (bytes < 1024 * 1024) {
      return `${Math.round(bytes / 1024)} KB`;
    }
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function renderInstallSnippet() {
    const pre = el("install-snippet");
    if (!pre) return;

    if (state.activeTab === "tar") {
      pre.textContent =
        `tar -xzf ${state.tarballName}\n` +
        `cd USB-Display-${state.ver}\n` +
        `./install.sh`;
    } else {
      pre.textContent =
        `git clone https://github.com/${REPO}.git\n` +
        `cd USB-Display\n` +
        `./install.sh`;
    }
  }

  function setupTabsAndCopy() {
    const tabTar = el("tab-tar");
    const tabGit = el("tab-git");
    const copyBtn = el("copy-cmd-btn");

    function selectTab(name) {
      state.activeTab = name;
      if (tabTar) tabTar.classList.toggle("is-active", name === "tar");
      if (tabGit) tabGit.classList.toggle("is-active", name === "git");
      renderInstallSnippet();
    }

    if (tabTar) tabTar.addEventListener("click", () => selectTab("tar"));
    if (tabGit) tabGit.addEventListener("click", () => selectTab("git"));

    if (copyBtn) {
      let resetTimer = null;
      copyBtn.addEventListener("click", async () => {
        const snippet = el("install-snippet")?.textContent || "";
        let copied = false;

        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(snippet);
            copied = true;
          }
        } catch {
          copied = false;
        }

        if (!copied) {
          const ta = document.createElement("textarea");
          ta.value = snippet;
          ta.setAttribute("readonly", "");
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          try {
            copied = document.execCommand("copy");
          } catch {
            copied = false;
          }
          document.body.removeChild(ta);
        }

        copyBtn.textContent = copied ? "[ COPIED ]" : "[ COPY FAILED ]";
        clearTimeout(resetTimer);
        resetTimer = setTimeout(() => {
          copyBtn.textContent = "[ COPY ]";
        }, 1800);
      });
    }
  }

  async function syncGitHub() {
    const fetchOpts = { headers: { Accept: "application/vnd.github+json" } };

    const [relRes, repoRes] = await Promise.allSettled([
      fetch(RELEASE_API, fetchOpts),
      fetch(REPO_API, fetchOpts),
    ]);

    if (repoRes.status === "fulfilled" && repoRes.value.ok) {
      try {
        const repoData = await repoRes.value.json();
        const starsEl = el("repo-stars");
        const countEl = el("repo-stars-count");
        if (starsEl && countEl && typeof repoData.stargazers_count === "number" && repoData.stargazers_count > 0) {
          countEl.textContent = String(repoData.stargazers_count);
          starsEl.classList.remove("is-hidden");
        }
      } catch {
        /* Keep star badge hidden on parse error */
      }
    }

    if (relRes.status === "fulfilled" && relRes.value.ok) {
      try {
        const rel = await relRes.value.json();
        const tag = rel.tag_name || state.tag;
        const cleanVer = tag.replace(/^v/i, "");
        const assets = Array.isArray(rel.assets) ? rel.assets : [];
        const tarAsset = assets.find(
          (a) => typeof a.name === "string" && a.name.endsWith(".tar.gz") && !a.name.endsWith(".sha256")
        );

        const dlUrl = tarAsset?.browser_download_url || rel.html_url || FALLBACK_RELEASE_URL;
        const fileName = tarAsset?.name || `USB-Display-${tag}.tar.gz`;
        const sizeLabel = formatSize(tarAsset?.size);

        state.tag = tag;
        state.ver = cleanVer;
        state.tarballName = fileName;
        renderInstallSnippet();

        if (el("panel-ver")) el("panel-ver").textContent = tag;

        const dlTargets = [el("nav-download"), el("download-btn"), el("download-btn-2"), el("download-btn-3")];
        dlTargets.forEach((node) => {
          if (node) node.href = dlUrl;
        });

        if (el("download-label")) el("download-label").textContent = `Download ${tag} (.tar.gz)`;
        if (el("download-label-2")) el("download-label-2").textContent = `Download ${tag} (.tar.gz)`;
        if (el("download-label-3")) el("download-label-3").textContent = `Download ${tag} (.tar.gz)`;

        if (el("file-size-label")) {
          el("file-size-label").textContent = sizeLabel ? `${fileName} (${sizeLabel})` : fileName;
        }
        return;
      } catch {
        /* Fall through cleanly */
      }
    }
  }

  function setStoryStep(index) {
    const idx = Math.max(0, Math.min(3, index));
    if (state.currentStep === idx && el(`scene-${idx + 1}`)?.classList.contains("is-active")) {
      return;
    }
    state.currentStep = idx;
    const cfg = STORY_STEPS[idx];

    for (let i = 0; i < 4; i += 1) {
      const sceneEl = el(`scene-${i + 1}`);
      if (sceneEl) sceneEl.classList.toggle("is-active", i === idx);
    }

    document.querySelectorAll(".guide-row").forEach((btn) => {
      const btnStep = Number(btn.getAttribute("data-step"));
      btn.classList.toggle("is-active", btnStep === idx);
    });

    if (el("sim-usb-icon")) {
      el("sim-usb-icon").textContent = cfg.usbText;
      el("sim-usb-icon").classList.toggle("is-linked", cfg.linked);
    }
    if (el("sim-progress-fill")) el("sim-progress-fill").style.width = cfg.progress;
  }

  function setupStoryInteractions() {
    setStoryStep(0);

    document.querySelectorAll(".guide-row").forEach((btn) => {
      btn.addEventListener("click", () => {
        const stepIdx = Number(btn.getAttribute("data-step"));
        setStoryStep(stepIdx);

        if (storySt && window.matchMedia("(min-width: 901px)").matches) {
          const span = storySt.end - storySt.start;
          const targetY = storySt.start + ((stepIdx + 0.5) / 4) * span;
          if (loco) {
            loco.scrollTo(targetY, { immediate: false });
          } else {
            window.scrollTo({ top: targetY, behavior: "smooth" });
          }
        }
      });
    });
  }

  function setupAnimations() {
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const hasGsap = typeof window.gsap !== "undefined";
    const hasScrollTrigger = typeof window.ScrollTrigger !== "undefined";
    const hasLoco = typeof window.LocomotiveScroll !== "undefined";

    if (hasGsap && hasScrollTrigger) {
      window.gsap.registerPlugin(window.ScrollTrigger);
    }

    if (hasLoco && !prefersReduced) {
      loco = new window.LocomotiveScroll({
        lenisOptions: {
          lerp: 0.085,
          duration: 1.2,
          smoothWheel: true,
        },
        scrollCallback: () => {
          if (hasScrollTrigger) window.ScrollTrigger.update();
        },
        initCustomTicker: (render) => {
          if (hasGsap) {
            locoTickerFn = () => render();
            window.gsap.ticker.add(locoTickerFn);
            window.gsap.ticker.lagSmoothing(0);
          }
        },
        destroyCustomTicker: () => {
          if (hasGsap && locoTickerFn) {
            window.gsap.ticker.remove(locoTickerFn);
            locoTickerFn = null;
          }
        },
      });
    }

    document.querySelectorAll("[data-scroll-to]").forEach((anchor) => {
      anchor.addEventListener("click", (ev) => {
        const href = anchor.getAttribute("href");
        if (!href || !href.startsWith("#")) return;
        const target = document.querySelector(href);
        if (!target) return;
        ev.preventDefault();
        if (loco) {
          loco.scrollTo(target, { offset: -64 });
        } else {
          target.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      });
    });

    if (prefersReduced || !hasGsap) {
      const docked = el("hero-docked-win");
      if (docked) {
        docked.style.opacity = "1";
        docked.style.transform = "none";
      }
      return;
    }

    const gsap = window.gsap;

    // Hero mask line + metadata stagger entrance
    gsap.from(".hero-headline .mask-line", {
      yPercent: 108,
      duration: 0.88,
      stagger: 0.11,
      ease: "power4.out",
      clearProps: "transform",
    });

    gsap.from(".hero-stagger", {
      y: 18,
      opacity: 0,
      duration: 0.72,
      stagger: 0.08,
      delay: 0.16,
      ease: "power3.out",
      clearProps: "opacity,transform",
    });

    function updateCableGeometry() {
      const board = el("schematic-board");
      const lPlug = el("laptop-usb-plug");
      const tPlug = el("tablet-usb-plug");
      const track = el("cable-track");
      const flow = el("cable-flow");
      const badge = el("wire-badge");
      if (!board || !lPlug || !tPlug || !track || !flow) return;

      const br = board.getBoundingClientRect();
      const lr = lPlug.getBoundingClientRect();
      const tr = tPlug.getBoundingClientRect();
      if (!br.width || !br.height) return;

      const stacked = window.matchMedia("(max-width: 900px)").matches;
      let d = "";
      let midX = 0;
      let midY = 0;

      if (stacked) {
        const x1 = lr.left + lr.width / 2 - br.left;
        const y1 = lr.bottom - br.top - 1;
        const x2 = tr.left + tr.width / 2 - br.left;
        const y2 = tr.top - br.top + 1;
        d = `M ${x1.toFixed(1)} ${y1.toFixed(1)} L ${x2.toFixed(1)} ${y2.toFixed(1)}`;
        midX = (x1 + x2) / 2;
        midY = (y1 + y2) / 2;
      } else {
        const x1 = lr.right - br.left - 1;
        const y1 = lr.top + lr.height / 2 - br.top;
        const x2 = tr.left - br.left + 1;
        const y2 = tr.top + tr.height / 2 - br.top;
        const dx = Math.max(44, (x2 - x1) * 0.52);
        d = `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${(x1 + dx).toFixed(1)} ${y1.toFixed(1)}, ${(x2 - dx).toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
        midX = (x1 + x2) / 2;
        midY = (y1 + y2) / 2;
      }

      track.setAttribute("d", d);
      flow.setAttribute("d", d);

      if (badge) {
        badge.style.left = `${midX.toFixed(1)}px`;
        badge.style.top = `${midY.toFixed(1)}px`;
      }

      const len = Math.max(80, Math.ceil(flow.getTotalLength() || 180));
      const dash = 26;
      flow.setAttribute("stroke-dasharray", `${dash} ${len + 24}`);
      if (cableTween) cableTween.kill();
      cableTween = gsap.fromTo(
        flow,
        { strokeDashoffset: dash },
        { strokeDashoffset: -len, duration: 1.45, ease: "none", repeat: -1 }
      );
    }

    updateCableGeometry();
    const boardEl = el("schematic-board");
    if (boardEl && typeof window.ResizeObserver !== "undefined") {
      new window.ResizeObserver(() => updateCableGeometry()).observe(boardEl);
    }
    window.addEventListener("resize", updateCableGeometry);

    // Laptop -> USB -> Tablet drag choreography
    const movingWin = el("hero-moving-win");
    const cursor = el("hero-cursor");
    const dockedWin = el("hero-docked-win");

    if (movingWin && cursor && dockedWin) {
      heroDragTl = gsap.timeline({
        delay: 0.45,
        repeat: -1,
        repeatDelay: 4.2,
      });

      heroDragTl
        .set(movingWin, { x: 0, y: 0, scale: 1, opacity: 1 })
        .set(cursor, { x: 0, y: 0, scale: 1, opacity: 1 })
        .set(dockedWin, { x: -24, opacity: 0 })
        .to(cursor, { x: -6, y: -4, scale: 0.9, duration: 0.35, ease: "power2.out" })
        .to(movingWin, { scale: 1.02, duration: 0.2, ease: "power2.out" }, "<")
        .to(
          [movingWin, cursor],
          {
            x: 68,
            opacity: 0,
            duration: 0.65,
            ease: "power2.in",
          },
          "+=0.12"
        )
        .to(
          dockedWin,
          {
            x: 0,
            opacity: 1,
            duration: 0.62,
            ease: "power3.out",
          },
          "-=0.15"
        );
    }

    if (hasScrollTrigger) {
      const ScrollTrigger = window.ScrollTrigger;

      // Scroll-choreographed Android debugging walkthrough (locks whole section on desktop)
      const mm = gsap.matchMedia();
      mm.add("(min-width: 901px)", () => {
        storySt = ScrollTrigger.create({
          trigger: "#story-pin",
          start: "top 62px",
          end: "+=1900",
          pin: true,
          scrub: true,
          anticipatePin: 1,
          onUpdate: (self) => {
            const p = Math.min(0.9999, Math.max(0, self.progress));
            const idx = Math.floor(p * 4);
            setStoryStep(idx);
          },
        });
        return () => {
          storySt = null;
        };
      });

      // Clean scroll reveals
      gsap.utils.toArray(".reveal-block").forEach((block) => {
        gsap.from(block, {
          y: 22,
          opacity: 0,
          duration: 0.68,
          ease: "power3.out",
          clearProps: "opacity,transform",
          scrollTrigger: {
            trigger: block,
            start: "top 88%",
            once: true,
          },
        });
      });

      window.addEventListener("load", () => ScrollTrigger.refresh(), { once: true });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    renderInstallSnippet();
    setupTabsAndCopy();
    setupStoryInteractions();
    setupAnimations();
    syncGitHub();
  });
})();
