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

  function submitForm(form) {
    if (!form) return;
    if (typeof form.requestSubmit === "function") {
      form.requestSubmit();
    } else {
      form.submit();
    }
  }

  function initDropdowns() {
    document.querySelectorAll("details.multi-dd").forEach(function (dd) {
      updateSummary(dd);
      dd.addEventListener("change", function () {
        updateSummary(dd);
        const form = dd.closest('form[data-auto-submit="true"]');
        if (form) {
          dd.dataset.dirty = "1";
        }
      });
      // For full-page auto-submit forms, defer reload until the dropdown closes
      // so users can select multiple options in one tap session.
      dd.addEventListener("toggle", function () {
        if (!dd.open && dd.dataset.dirty === "1") {
          delete dd.dataset.dirty;
          submitForm(dd.closest('form[data-auto-submit="true"]'));
        }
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

  // Auto-refresh non-HTMX controls outside multi-select dropdowns immediately.
  document.querySelectorAll('form[data-auto-submit="true"]').forEach(function (form) {
    form.addEventListener("change", function (ev) {
      if (ev.target && ev.target.closest("details.multi-dd")) {
        return;
      }
      submitForm(form);
    });
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initDropdowns);
  } else {
    initDropdowns();
  }
})();
