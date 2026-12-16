document.addEventListener("DOMContentLoaded", () => {
  const loader = document.getElementById("loader");
  const loaderText = document.getElementById("loaderText");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const behavior = reducedMotion ? "auto" : "smooth";

  const resetLoader = () => {
    loader?.classList.add("hide");
    loader?.setAttribute("aria-hidden", "true");
    document.querySelectorAll("form[data-action]").forEach(form => {
      delete form.dataset.submitting;
      form.removeAttribute("aria-busy");
      form.querySelectorAll("button[type=submit]").forEach(button => button.disabled = false);
    });
  };
  resetLoader();
  window.addEventListener("pageshow", resetLoader);

  document.querySelectorAll("form[data-action]").forEach(form => {
    form.addEventListener("submit", event => {
      if (form.dataset.action === "clear" && !window.confirm("Permanently delete your current dataset?")) {
        event.preventDefault();
        return;
      }
      if (form.dataset.submitting) { event.preventDefault(); return; }
      form.dataset.submitting = "true";
      form.setAttribute("aria-busy", "true");
      const currentAction = form.dataset.action;
      if (loaderText) loaderText.textContent = currentAction === "forecast" ? "Updating Forecast…" :
        currentAction === "recommend" ? "Generating Recommendations…" :
        currentAction === "clear" ? "Deleting Dataset…" :
        currentAction === "filter" ? "Updating Sales Explorer…" : "Analyzing Dataset…";
      loader?.classList.remove("hide");
      loader?.setAttribute("aria-hidden", "false");
      form.querySelectorAll("button[type=submit]").forEach(button => button.disabled = true);
      try {
        sessionStorage.setItem("market_result_section", currentAction === "forecast" ? "forecast" :
          currentAction === "recommend" ? "recommendation" : currentAction === "filter" ? "explorer" : "overview");
      } catch (_) { /* storage may be disabled; form still works */ }
    });
  });
  try {
    const id = sessionStorage.getItem("market_result_section");
    sessionStorage.removeItem("market_result_section");
    const target = id && document.getElementById(id);
    if (target) {
      // Align the URL and scroll target so the old #overview fragment cannot win.
      history.replaceState(null, "", "#" + id);
      requestAnimationFrame(() => target.scrollIntoView({behavior: "instant"}));
    }
  } catch (_) { /* optional UX enhancement */ }

  // Native fragment navigation preserves URL, keyboard behavior and history.
  // On a small screen, collapse the expanded menu before aligning the destination.
  document.querySelectorAll('#navbarNav a[href^="#"]').forEach(link => {
    link.addEventListener("click", event => {
      const menu = document.getElementById("navbarNav");
      const href = link.getAttribute("href");
      const target = document.getElementById(href.slice(1));
      if (!target || !menu?.classList.contains("show") || !window.bootstrap?.Collapse) return;
      event.preventDefault();
      menu.addEventListener("hidden.bs.collapse", () => {
        if (location.hash !== href) history.pushState(null, "", href);
        target.scrollIntoView({behavior});
      }, {once:true});
      window.bootstrap.Collapse.getOrCreateInstance(menu).hide();
    });
  });

  // Keep the dashboard open and report a failed export inline.
  // The ordinary POST form remains available when JavaScript is disabled.
  if (window.fetch && window.URL?.createObjectURL) {
    document.querySelectorAll("form[data-download]").forEach(form => {
      form.addEventListener("submit", async event => {
        event.preventDefault();
        if (form.dataset.downloading) return;
        form.dataset.downloading = "true";
        const button = form.querySelector('button[type="submit"]');
        const feedback = form.querySelector(".download-feedback") ||
          form.closest(".report-actions")?.querySelector(".download-feedback");
        const show = (text, error=false) => {
          if (feedback) {
            feedback.hidden = false;
            feedback.textContent = text;
            feedback.classList.toggle("text-danger", error);
            feedback.classList.toggle("text-secondary", !error);
          }
        };
        button.disabled = true;
        form.setAttribute("aria-busy", "true");
        show("Preparing CSV…");
        try {
          // The hidden input named "action" shadows form.action in the DOM.
          const endpoint = form.getAttribute("action") || window.location.pathname;
          const response = await fetch(endpoint, {
            method:"POST", body:new FormData(form), credentials:"same-origin",
            cache:"no-store"
          });
          if (!response.ok || !response.headers.get("Content-Type")?.startsWith("text/csv")) {
            throw new Error(response.status === 429 ? "Too many requests. Try again shortly." :
              response.status === 413 ? "The export is too large. Try a smaller dataset." :
              "The report could not be generated. Check the active dataset and retry.");
          }
          const blob = await response.blob();
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = form.dataset.download;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 30000);
          show("CSV prepared. Check your downloads.");
        } catch (error) {
          show(error.message || "Download failed. Please retry.", true);
        } finally {
          button.disabled = false;
          form.removeAttribute("aria-busy");
          delete form.dataset.downloading;
        }
      });
    });
  }

  const navLinks = [...document.querySelectorAll(".nav-link[href^='#']")];
  const sections = navLinks.map(link => document.getElementById(link.getAttribute("href").slice(1))).filter(Boolean);
  const back = document.getElementById("backToTop");
  const progress = document.getElementById("progressBar");
  let ticking = false;
  const updateScroll = () => {
    const y = window.scrollY;
    let current = sections[0]?.id;
    const navHeight = document.querySelector(".navbar")?.offsetHeight || 80;
    sections.forEach(section => { if (section.getBoundingClientRect().top <= navHeight + 90) current = section.id; });
    navLinks.forEach(link => {
      const active = link.getAttribute("href") === "#" + current;
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "location"); else link.removeAttribute("aria-current");
    });
    back?.classList.toggle("show", y > 400);
    const height = document.documentElement.scrollHeight - document.documentElement.clientHeight;
    if (progress) progress.style.width = (height > 0 ? Math.min(100, 100 * y / height) : 0) + "%";
    ticking = false;
  };
  window.addEventListener("scroll", () => {
    if (!ticking) { ticking = true; requestAnimationFrame(updateScroll); }
  }, {passive: true});
  updateScroll();
  back?.addEventListener("click", () => window.scrollTo({top: 0, behavior}));

  const segmentSearch = document.getElementById("segmentSearch");
  const rows = [...document.querySelectorAll(".segmentation-scroll tbody tr")];
  const resultCount = document.getElementById("segmentCount");
  const rowText = rows.map(row => row.textContent.toLowerCase());
  const filterSegments = () => {
    const query = segmentSearch?.value.trim().toLowerCase() || "";
    let matches = 0;
    rows.forEach((row, index) => { const visible = rowText[index].includes(query); row.hidden = !visible; if (visible) matches++; });
    if (resultCount) resultCount.textContent = matches + " of " + rows.length + " displayed customers";
  };
  if (segmentSearch) { segmentSearch.addEventListener("input", filterSegments); filterSegments(); }

  // The dataset picker is a progressive enhancement: server validation remains authoritative.
  document.getElementById("csvFile")?.addEventListener("change", event => {
    const file = event.target.files[0];
    event.target.setCustomValidity(file && file.size > 3 * 1024 * 1024 ? "Select a CSV no larger than 3 MB." : "");
  });
});
