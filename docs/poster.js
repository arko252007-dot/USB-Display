(() => {
  "use strict";

  function initFooterPoster() {
    const poster = document.getElementById("footer-poster");
    if (!poster) return;

    const baseRow = poster.querySelector(".poster-base");
    if (!baseRow) return;

    if (!poster.querySelector(".poster-glow")) {
      const glowRow = baseRow.cloneNode(true);
      glowRow.classList.remove("poster-base");
      glowRow.classList.add("poster-glow");
      glowRow.setAttribute("aria-hidden", "true");
      poster.appendChild(glowRow);
    }

    const baseChars = Array.from(baseRow.querySelectorAll(".fp-char"));
    const glowChars = Array.from(poster.querySelectorAll(".poster-glow .fp-char"));

    const hasGsap = typeof window.gsap !== "undefined";
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (hasGsap && !prefersReduced && typeof window.ScrollTrigger !== "undefined") {
      window.gsap.registerPlugin(window.ScrollTrigger);
      const count = Math.max(1, baseChars.length);
      window.gsap.from([...baseChars, ...glowChars], {
        yPercent: 105,
        stagger: (idx) => (idx % count) * 0.025,
        duration: 0.52,
        ease: "power4.out",
        clearProps: "transform",
        scrollTrigger: {
          trigger: poster,
          start: "top bottom",
          once: true,
        },
      });
    }

    let targetX = -400;
    let targetY = -400;
    let curX = -400;
    let curY = -400;
    let active = false;
    let rafId = 0;

    function tick() {
      curX += (targetX - curX) * 0.22;
      curY += (targetY - curY) * 0.22;
      poster.style.setProperty("--mx", `${curX.toFixed(1)}px`);
      poster.style.setProperty("--my", `${curY.toFixed(1)}px`);

      if (active || Math.abs(targetX - curX) > 0.4 || Math.abs(targetY - curY) > 0.4) {
        rafId = requestAnimationFrame(tick);
      } else {
        rafId = 0;
      }
    }

    function updateCoords(clientX, clientY, snap) {
      const r = poster.getBoundingClientRect();
      targetX = clientX - r.left;
      targetY = clientY - r.top;
      if (snap) {
        curX = targetX;
        curY = targetY;
        poster.style.setProperty("--mx", `${curX.toFixed(1)}px`);
        poster.style.setProperty("--my", `${curY.toFixed(1)}px`);
      }
      if (!rafId) {
        rafId = requestAnimationFrame(tick);
      }
    }

    poster.addEventListener("pointerenter", (ev) => {
      active = true;
      poster.style.setProperty("--spot-op", "1");
      updateCoords(ev.clientX, ev.clientY, true);
    });

    poster.addEventListener("pointermove", (ev) => {
      if (!active) {
        active = true;
        poster.style.setProperty("--spot-op", "1");
      }
      updateCoords(ev.clientX, ev.clientY, false);
    });

    poster.addEventListener("pointerleave", () => {
      active = false;
      poster.style.setProperty("--spot-op", "0");
    });
  }

  document.addEventListener("DOMContentLoaded", initFooterPoster);
})();
