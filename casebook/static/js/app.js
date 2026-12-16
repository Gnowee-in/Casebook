// Small client helpers for Casebook. Everything else is HTMX.
(function () {
  "use strict";

  // Toasts -----------------------------------------------------------------
  function hideLater(el) {
    setTimeout(function () {
      el.classList.add("is-hiding");
      setTimeout(function () { el.remove(); }, 300);
    }, 4000);
  }

  function showToast(message, kind) {
    var box = document.getElementById("toasts");
    if (!box || !message) return;
    var el = document.createElement("div");
    el.className = "toast" + (kind === "error" ? " toast-error" : "");
    el.textContent = message;
    box.appendChild(el);
    hideLater(el);
  }
  window.casebookToast = showToast;

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("#toasts [data-autohide]").forEach(hideLater);
  });

  document.body.addEventListener("toast", function (e) {
    showToast(e.detail.message, e.detail.kind);
  });

  document.body.addEventListener("htmx:responseError", function (e) {
    var xhr = e.detail.xhr;
    if (xhr && xhr.getResponseHeader("HX-Trigger")) return; // server already sent a toast
    showToast("Something went wrong (" + (xhr ? xhr.status : "?") + "). Try again.", "error");
  });

  document.body.addEventListener("htmx:sendError", function () {
    showToast("Can't reach the server. Check your connection.", "error");
  });

  // Dialogs ----------------------------------------------------------------
  function openDialogs(root) {
    root = root || document;
    var found = Array.prototype.slice.call(root.querySelectorAll("dialog[data-open]"));
    if (root.matches && root.matches("dialog[data-open]")) found.unshift(root);
    found.forEach(function (d) {
      d.removeAttribute("data-open");
      if (!d.open) d.showModal();
      d.addEventListener("close", function () { d.remove(); }, { once: true });
    });
  }

  document.addEventListener("htmx:load", function (e) { openDialogs(e.target); });
  document.addEventListener("DOMContentLoaded", function () { openDialogs(document); });

  document.addEventListener("click", function (e) {
    var closer = e.target.closest("[data-close-dialog]");
    if (closer) {
      var d = closer.closest("dialog");
      if (d) d.close();
      return;
    }
    // Click on the backdrop closes the dialog.
    if (e.target.tagName === "DIALOG" && e.target.open) {
      var r = e.target.getBoundingClientRect();
      var inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
      if (!inside) e.target.close();
    }
  });

  // Close an open dialog after a successful request inside it, when asked.
  document.body.addEventListener("closeDialog", function () {
    document.querySelectorAll("dialog[open]").forEach(function (d) { d.close(); });
  });

  // Listbox (custom dropdown) ----------------------------------------------
  function closeAll(except) {
    document.querySelectorAll("[data-listbox]").forEach(function (lb) {
      if (lb === except) return;
      var panel = lb.querySelector(".listbox-panel");
      var trigger = lb.querySelector("[data-listbox-trigger]");
      if (panel && !panel.hidden) {
        panel.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
      }
    });
  }

  function options(lb) {
    return Array.prototype.slice.call(lb.querySelectorAll("[role=option]"));
  }

  function setActive(lb, idx) {
    var opts = options(lb);
    if (!opts.length) return;
    idx = Math.max(0, Math.min(opts.length - 1, idx));
    opts.forEach(function (o, i) { o.dataset.active = i === idx ? "true" : "false"; });
    opts[idx].scrollIntoView({ block: "nearest" });
  }

  function activeIndex(lb) {
    var opts = options(lb);
    for (var i = 0; i < opts.length; i++) if (opts[i].dataset.active === "true") return i;
    return 0;
  }

  function openListbox(lb) {
    closeAll(lb);
    var panel = lb.querySelector(".listbox-panel");
    panel.hidden = false;
    lb.querySelector("[data-listbox-trigger]").setAttribute("aria-expanded", "true");
    setActive(lb, activeIndex(lb));
  }

  document.addEventListener("click", function (e) {
    var trigger = e.target.closest("[data-listbox-trigger]");
    if (trigger) {
      var lb = trigger.closest("[data-listbox]");
      var panel = lb.querySelector(".listbox-panel");
      if (panel.hidden) openListbox(lb); else closeAll();
      return;
    }
    if (!e.target.closest("[data-listbox]")) closeAll();
  });

  document.addEventListener("keydown", function (e) {
    var lb = e.target.closest && e.target.closest("[data-listbox]");
    if (!lb) return;
    var panel = lb.querySelector(".listbox-panel");
    if (e.key === "Escape") {
      closeAll();
      lb.querySelector("[data-listbox-trigger]").focus();
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (panel.hidden) { openListbox(lb); return; }
      setActive(lb, activeIndex(lb) + (e.key === "ArrowDown" ? 1 : -1));
      return;
    }
    if (e.key === "Enter" && !panel.hidden) {
      e.preventDefault();
      var opt = options(lb)[activeIndex(lb)];
      if (opt) opt.click();
    }
  });

  // Switches (role="switch") flip their state right away; the server confirms.
  document.addEventListener("click", function (e) {
    var sw = e.target.closest("button[role=switch]");
    if (!sw) return;
    sw.setAttribute("aria-checked", sw.getAttribute("aria-checked") === "true" ? "false" : "true");
  });

  // Show the picked file name next to a file input.
  document.addEventListener("change", function (e) {
    var input = e.target;
    if (input.type !== "file" || !input.dataset.fileLabel) return;
    var label = document.getElementById(input.dataset.fileLabel);
    if (label) label.textContent = input.files.length ? input.files[0].name : label.dataset.empty || "";
  });
})();
