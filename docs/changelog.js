(() => {
  "use strict";

  const REPO = "arko252007-dot/USB-Display";
  const CHANGELOG_RAW = `https://raw.githubusercontent.com/${REPO}/main/CHANGELOG.md`;
  const RELEASE_API = `https://api.github.com/repos/${REPO}/releases/latest`;
  const REPO_API = `https://api.github.com/repos/${REPO}`;

  let loco = null;

  function el(id) {
    return document.getElementById(id);
  }

  function appendInline(parent, text, allowStrong = true) {
    const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\))/g;
    let last = 0;
    let m;

    while ((m = tokenRe.exec(text)) !== null) {
      if (m.index > last) {
        parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      }
      const token = m[0];
      if (token.startsWith("`")) {
        const code = document.createElement("code");
        code.textContent = token.slice(1, -1);
        parent.appendChild(code);
      } else if (token.startsWith("**") && allowStrong) {
        const strong = document.createElement("strong");
        appendInline(strong, token.slice(2, -2), false);
        parent.appendChild(strong);
      } else if (m[2] && m[3]) {
        const a = document.createElement("a");
        a.href = m[3];
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = m[2];
        a.style.textDecoration = "underline";
        parent.appendChild(a);
      }
      last = tokenRe.lastIndex;
    }

    if (last < text.length) {
      parent.appendChild(document.createTextNode(text.slice(last)));
    }
  }

  function renderChangelog(container, markdown) {
    container.replaceChildren();
    const lines = String(markdown || "").replace(/\r\n/g, "\n").split("\n");

    let currentCard = null;
    let currentBody = null;
    let currentList = null;
    let releaseIndex = 0;

    function closeList() {
      currentList = null;
    }

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) {
        closeList();
        continue;
      }

      if (line.startsWith("# ") || (!currentCard && !line.startsWith("## "))) {
        continue;
      }

      const relMatch = line.match(/^##\s+\[?([^\]\s]+)\]?(?:\s+-\s+(.+))?$/);
      if (relMatch) {
        closeList();
        const ver = relMatch[1];

        const card = document.createElement("article");
        card.className = "cl-card";

        const head = document.createElement("div");
        head.className = "cl-card-head";

        const verGroup = document.createElement("div");
        verGroup.className = "cl-ver-group";

        const h2 = document.createElement("h2");
        h2.className = "cl-ver";
        h2.textContent = ver;
        verGroup.appendChild(h2);

        if (releaseIndex === 0) {
          const pill = document.createElement("span");
          pill.className = "cl-latest-tag";
          pill.textContent = "LATEST";
          verGroup.appendChild(pill);
        }

        head.appendChild(verGroup);

        const body = document.createElement("div");
        body.className = "cl-card-body";

        card.appendChild(head);
        card.appendChild(body);
        container.appendChild(card);

        currentCard = card;
        currentBody = body;
        releaseIndex += 1;
        continue;
      }

      if (!currentBody) continue;

      if (line.startsWith(">")) {
        closeList();
        const text = line.replace(/^>\s*/, "");
        if (!text) continue;
        const note = document.createElement("div");
        note.className = "cl-note";
        appendInline(note, text);
        currentBody.appendChild(note);
        continue;
      }

      if (line.startsWith("### ")) {
        closeList();
        const h3 = document.createElement("h3");
        h3.className = "cl-group-title";
        h3.textContent = line.replace(/^###\s+/, "");
        currentBody.appendChild(h3);
        continue;
      }

      if (/^[-*]\s+/.test(line)) {
        if (!currentList) {
          currentList = document.createElement("ul");
          currentList.className = "cl-list";
          currentBody.appendChild(currentList);
        }
        const li = document.createElement("li");
        appendInline(li, line.replace(/^[-*]\s+/, ""));
        currentList.appendChild(li);
        continue;
      }

      closeList();
      const p = document.createElement("p");
      appendInline(p, line);
      currentBody.appendChild(p);
    }

    if (!container.hasChildNodes()) {
      const box = document.createElement("div");
      box.className = "cl-loading";
      box.textContent = "Unable to load changelog right now. Check CHANGELOG.md directly on GitHub.";
      container.appendChild(box);
    }
  }

  async function loadPageData() {
    const fetchOpts = { headers: { Accept: "application/vnd.github+json" } };
    const [clRes, relRes, repoRes] = await Promise.allSettled([
      fetch(CHANGELOG_RAW),
      fetch(RELEASE_API, fetchOpts),
      fetch(REPO_API, fetchOpts),
    ]);

    const feed = el("changelog-feed");
    if (feed) {
      if (clRes.status === "fulfilled" && clRes.value.ok) {
        const md = await clRes.value.text();
        renderChangelog(feed, md);
        if (window.ScrollTrigger) {
          window.ScrollTrigger.refresh();
        }
        if (window.gsap && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
          window.gsap.from(".cl-card", {
            y: 22,
            opacity: 0,
            duration: 0.65,
            stagger: 0.1,
            ease: "power3.out",
            clearProps: "opacity,transform",
          });
        }
      } else {
        const box = document.createElement("div");
        box.className = "cl-loading";
        box.textContent = "Could not load CHANGELOG.md automatically. Open CHANGELOG.md on GitHub above.";
        feed.replaceChildren(box);
      }
    }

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
        /* Ignore */
      }
    }

    if (relRes.status === "fulfilled" && relRes.value.ok) {
      try {
        const rel = await relRes.value.json();
        const assets = Array.isArray(rel.assets) ? rel.assets : [];
        const tarAsset = assets.find(
          (a) => typeof a.name === "string" && a.name.endsWith(".tar.gz") && !a.name.endsWith(".sha256")
        );
        if (el("nav-download")) {
          el("nav-download").href = tarAsset?.browser_download_url || rel.html_url || el("nav-download").href;
        }
      } catch {
        /* Keep default link */
      }
    }
  }

  function setupScroll() {
    if (typeof window.LocomotiveScroll !== "undefined" && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      loco = new window.LocomotiveScroll({
        lenisOptions: {
          lerp: 0.085,
          duration: 1.15,
          smoothWheel: true,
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
  }

  document.addEventListener("DOMContentLoaded", () => {
    setupScroll();
    loadPageData();
  });
})();
