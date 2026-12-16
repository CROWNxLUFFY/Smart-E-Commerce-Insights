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
    if (id && document.getElementById(id)) {
      requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({behavior: "auto"}));
    }
  } catch (_) { /* optional UX enhancement */ }

  document.querySelectorAll('a[href^="#"]').forEach(link => {
    link.addEventListener("click", event => {
      const href = link.getAttribute("href");
      if (href === "#") {
        event.preventDefault(); window.scrollTo({top: 0, behavior});
        return;
      }
      const target = document.getElementById(href.slice(1));
      if (!target) return;
      event.preventDefault();
      target.scrollIntoView({behavior});
      const menu = document.getElementById("navbarNav");
      if (menu?.classList.contains("show") && window.bootstrap?.Collapse) {
        window.bootstrap.Collapse.getOrCreateInstance(menu).hide();
      }
    });
  });

  const navLinks = [...document.querySelectorAll(".nav-link[href^='#']")];
  const sections = navLinks.map(link => document.getElementById(link.getAttribute("href").slice(1))).filter(Boolean);
  const back = document.getElementById("backToTop");
  const progress = document.getElementById("progressBar");
  let ticking = false;
  const updateScroll = () => {
    const y = window.scrollY;
    let current = sections[0]?.id;
    sections.forEach(section => { if (section.getBoundingClientRect().top <= 180) current = section.id; });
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
  const filterSegments = () => {
    const query = segmentSearch?.value.trim().toLowerCase() || "";
    let matches = 0;
    rows.forEach(row => { const visible = row.textContent.toLowerCase().includes(query); row.hidden = !visible; if (visible) matches++; });
    if (resultCount) resultCount.textContent = matches + " of " + rows.length + " customers";
  };
  if (segmentSearch) { segmentSearch.addEventListener("input", filterSegments); filterSegments(); }

  // The dataset picker is a progressive enhancement: server validation remains authoritative.
  document.getElementById("csvFile")?.addEventListener("change", event => {
    const file = event.target.files[0];
    event.target.setCustomValidity(file && file.size > 3 * 1024 * 1024 ? "Select a CSV no larger than 3 MB." : "");
  });
});
