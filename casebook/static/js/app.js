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
  // Preload links on mousedown (htmx preload extension). Only page links get
  // it: on a form the extension would fetch every option of every dropdown,
  // and downloads (hx-boost="false") should not be fetched early.
  document.addEventListener("htmx:beforeProcessNode", function (e) {
    var root = e.target;
    if (!root.querySelectorAll) return;
    var links = Array.prototype.slice.call(root.querySelectorAll("a[href]"));
    if (root.matches && root.matches("a[href]")) links.push(root);
    links.forEach(function (a) {
      var href = a.getAttribute("href");
      if (a.hasAttribute("preload") || a.target === "_blank" || a.hasAttribute("download")) return;
      if (!href || href.charAt(0) !== "/" || a.closest("[hx-boost=false]")) return;
      a.setAttribute("preload", "mousedown");
    });
  });

  // Boosted navigation swaps <body> in place, so flashed toasts arrive with
  // the new content instead of on a page load.
  document.addEventListener("htmx:load", function (e) {
    var root = e.target;
    if (!root.querySelectorAll) return;
    root.querySelectorAll("[data-scroll-end]").forEach(function (el) {
      el.scrollLeft = el.scrollWidth;
    });
    root.querySelectorAll("#toasts [data-autohide], [data-autohide].toast").forEach(function (el) {
      if (el.dataset.autohideSet) return;
      el.dataset.autohideSet = "1";
      hideLater(el);
    });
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

  // Confirm marks: live totals, changed criteria and the rule prompt ----------
  function fmtMark(v) {
    return Number.isInteger(v) ? String(v) : v.toFixed(1);
  }

  function updateMarks(form) {
    var total = 0, ai = 0, aiKnown = true;
    form.querySelectorAll("[data-q]").forEach(function (sec) {
      var qt = 0, qai = 0, qaiKnown = true;
      sec.querySelectorAll("[data-mark]").forEach(function (inp) {
        var v = parseFloat(inp.value);
        var a = inp.dataset.ai;
        qt += isNaN(v) ? 0 : v;
        if (a === "") qaiKnown = false; else qai += parseFloat(a);
        var changed = a !== "" && !isNaN(v) && v !== parseFloat(a);
        var row = inp.closest("[data-crit]");
        row.dataset.changed = changed ? "true" : "false";
        var struck = row.querySelector("[data-ai-struck]");
        if (struck) struck.hidden = !changed;
        var mark = row.querySelector(".crit-icon");
        var max = parseFloat(inp.max);
        if (mark && !isNaN(v)) {
          mark.textContent = v >= max ? "\u2713" : v > 0 ? "\u00bd" : "\u2715";
          mark.className = "crit-icon w-4 flex-none text-center " +
            (v >= max ? "text-green-700" : v > 0 ? "text-amber-600" : "text-red-700");
        }
      });
      var diff = qaiKnown && qt !== qai;
      var qTotal = sec.querySelector("[data-q-total]");
      if (qTotal) qTotal.textContent = fmtMark(qt);
      var qAi = sec.querySelector("[data-q-ai]");
      if (qAi) qAi.hidden = !diff;
      sec.classList.toggle("q-changed", diff);
      var prompt = sec.querySelector("[data-rule-prompt]");
      if (prompt && !prompt.dataset.locked) {
        prompt.hidden = !diff;
        var dir = prompt.querySelector("[data-dir]");
        if (dir) dir.textContent = qt > qai ? "more" : "less";
      }
      total += qt; ai += qai;
      if (!qaiKnown) aiKnown = false;
    });
    form.querySelectorAll("[data-your-total]").forEach(function (el) { el.textContent = fmtMark(total); });
    var aiEl = form.querySelector("[data-ai-total]");
    if (aiEl) aiEl.classList.toggle("line-through", aiKnown && total !== ai);
  }

  document.addEventListener("input", function (e) {
    if (e.target.matches && e.target.matches("[data-mark]")) updateMarks(e.target.closest("[data-marks-form]"));
  });
  document.addEventListener("htmx:load", function (e) {
    var root = e.target;
    var forms = root.matches && root.matches("[data-marks-form]") ? [root] : root.querySelectorAll("[data-marks-form]");
    Array.prototype.forEach.call(forms, updateMarks);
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

  // When a job shown in a [data-job-refresh] box finishes, redraw the page in
  // place so new or rewritten cases appear without a manual reload.
  document.addEventListener("jobDone", function (e) {
    var box = e.target.closest && e.target.closest("[data-job-refresh]");
    if (!box) return;
    var msg = e.detail && e.detail.message;
    htmx.ajax("GET", location.pathname + location.search, { target: "body", swap: "innerHTML" }).then(function () {
      if (msg) showToast(msg, "success");
    });
  });

  // Confirm dialogs. Replaces the browser's confirm() for every hx-confirm.
  // The question is the hx-confirm text; optional data-confirm-title,
  // data-confirm-action (button label) and data-confirm-danger refine it.
  document.addEventListener("htmx:confirm", function (e) {
    var question = e.detail.question;
    if (!question) return; // no hx-confirm: let the request go
    e.preventDefault();
    var elt = e.detail.elt;
    var d = document.createElement("dialog");
    d.className = "dialog";
    d.setAttribute("aria-labelledby", "confirm-title");
    d.innerHTML =
      '<div class="flex flex-col gap-5 p-6">' +
      '  <div class="flex flex-col gap-1.5">' +
      '    <h2 id="confirm-title" class="text-lg font-semibold"></h2>' +
      '    <p class="text-sm text-zinc-500"></p>' +
      "  </div>" +
      '  <div class="flex flex-wrap justify-end gap-2">' +
      '    <button type="button" class="btn btn-outline" data-close-dialog>Cancel</button>' +
      '    <button type="button" class="btn" data-confirm-ok></button>' +
      "  </div>" +
      "</div>";
    d.querySelector("h2").textContent = elt.dataset.confirmTitle || question;
    var body = d.querySelector("p");
    if (elt.dataset.confirmTitle) body.textContent = question; else body.remove();
    var ok = d.querySelector("[data-confirm-ok]");
    ok.textContent = elt.dataset.confirmAction || "Continue";
    ok.classList.add(elt.hasAttribute("data-confirm-danger") ? "btn-destructive" : "btn-primary");
    ok.addEventListener("click", function () {
      d.close();
      e.detail.issueRequest(true); // true: skip the browser confirm
    });
    d.addEventListener("close", function () { d.remove(); }, { once: true });
    document.body.appendChild(d);
    d.showModal();
    ok.focus();
  });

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

  // Drag and drop onto [data-dropzone] (a label wrapping a file input). The
  // dropped PDF is put into the input and a change event fires, so the file
  // name label and any hx-trigger="change" form react as if it was browsed.
  function hasFiles(e) {
    return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") !== -1;
  }
  function isPdf(file) {
    return file.type === "application/pdf" || /\.pdf$/i.test(file.name);
  }
  document.addEventListener("dragover", function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault(); // never let the browser open a dropped file
    var zone = e.target.closest && e.target.closest("[data-dropzone]");
    e.dataTransfer.dropEffect = zone ? "copy" : "none";
    if (zone) zone.dataset.dragover = "";
  });
  document.addEventListener("dragleave", function (e) {
    var zone = e.target.closest && e.target.closest("[data-dropzone]");
    if (zone && !zone.contains(e.relatedTarget)) delete zone.dataset.dragover;
  });
  document.addEventListener("drop", function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    document.querySelectorAll("[data-dropzone][data-dragover]").forEach(function (z) { delete z.dataset.dragover; });
    var zone = e.target.closest && e.target.closest("[data-dropzone]");
    var input = zone && zone.querySelector("input[type=file]");
    if (!input) return;
    var file = Array.prototype.find.call(e.dataTransfer.files, isPdf);
    if (!file) {
      showToast("Drop a PDF file.", "error");
      return;
    }
    var dt = new DataTransfer();
    dt.items.add(file);
    input.files = dt.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });

  // Show the picked file name next to a file input.
  document.addEventListener("change", function (e) {
    var input = e.target;
    if (input.type !== "file" || !input.dataset.fileLabel) return;
    var label = document.getElementById(input.dataset.fileLabel);
    if (label) label.textContent = input.files.length ? input.files[0].name : label.dataset.empty || "";
  });
})();
