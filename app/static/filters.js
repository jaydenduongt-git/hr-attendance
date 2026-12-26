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

  // Handle tap/click on autocomplete suggestion (<button data-ac-value="...">).
  document.addEventListener("click", function (ev) {
    const item = ev.target.closest ? ev.target.closest(".ac-item") : null;
    if (item) {
      const wrap = item.closest(".ac-wrap");
      const input = wrap ? wrap.querySelector('input[type="search"]') : null;
      const slot = wrap ? wrap.querySelector(".ac-slot") : null;
      if (input) {
        input.value = item.dataset.acValue || "";
        if (slot) slot.innerHTML = "";
        const form = input.closest("form");
        if (form) {
          if (form.dataset.autoSubmit === "true") {
            submitForm(form);
          } else {
            // Trigger HTMX change/refresh immediately.
            input.dispatchEvent(new Event("change", { bubbles: true }));
          }
        }
      }
      return;
    }

    // Close open autocomplete popups when clicking outside.
    document.querySelectorAll(".ac-wrap").forEach(function (wrap) {
      if (!wrap.contains(ev.target)) {
        const slot = wrap.querySelector(".ac-slot");
        if (slot) slot.innerHTML = "";
      }
    });

    // Close open dropdowns when clicking outside.
    document.querySelectorAll("details.multi-dd[open]").forEach(function (dd) {
      if (!dd.contains(ev.target)) {
        dd.removeAttribute("open");
      }
    });
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") {
      document.querySelectorAll(".ac-slot").forEach(function (slot) {
        slot.innerHTML = "";
      });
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
