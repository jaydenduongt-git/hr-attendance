// Progressive enhancement for native <details class="multi-dd"> dropdowns.
// Strictly external ('self') to satisfy Content-Security-Policy (no inline JS).
(function () {
  function updateSummary(dd) {
    const summary = dd.querySelector("summary");
    if (!summary) return;
    const baseLabel = dd.dataset.label || "";
    const checked = Array.from(dd.querySelectorAll('input[type="checkbox"]:checked'));
    if (checked.length === 0) {
      summary.textContent = baseLabel + ": Tất cả ▾";
      return;
    }
    const labels = checked.map(function (cb) {
      const span = cb.parentElement ? cb.parentElement.querySelector("span") : null;
      return span ? span.textContent.trim().replace(/\s*\(\d+\)$/, "") : cb.value;
    });
    if (labels.length <= 2) {
      summary.textContent = baseLabel + " (" + checked.length + "): " + labels.join(", ") + " ▾";
    } else {
      summary.textContent = baseLabel + " (" + checked.length + "): " + labels.slice(0, 2).join(", ") + "… ▾";
    }
  }

  function initDropdowns() {
    document.querySelectorAll("details.multi-dd").forEach(function (dd) {
      updateSummary(dd);
      dd.addEventListener("change", function () {
        updateSummary(dd);
      });
    });
  }

  // Close open dropdowns when clicking outside or pressing Escape.
  document.addEventListener("click", function (ev) {
    document.querySelectorAll("details.multi-dd[open]").forEach(function (dd) {
      if (!dd.contains(ev.target)) {
        dd.removeAttribute("open");
      }
    });
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") {
      document.querySelectorAll("details.multi-dd[open]").forEach(function (dd) {
        dd.removeAttribute("open");
      });
    }
  });

  // Auto-refresh non-HTMX filter forms right away on selection change.
  document.querySelectorAll('form[data-auto-submit="true"]').forEach(function (form) {
    form.addEventListener("change", function () {
      if (typeof form.requestSubmit === "function") {
        form.requestSubmit();
      } else {
        form.submit();
      }
    });
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initDropdowns);
  } else {
    initDropdowns();
  }
})();
