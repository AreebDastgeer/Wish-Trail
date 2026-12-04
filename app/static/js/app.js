(function () {
  "use strict";

  var OVERLAY_DELAY_MS = 1000;
  var ERROR_TEXT = "Something went wrong. Please check your connection and try again.";
  var timerHandle = null;

  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  function showError(text) {
    var box = document.getElementById("flash-messages");
    if (!box) {
      box = document.createElement("div");
      box.id = "flash-messages";
      var main = document.querySelector("main") || document.body;
      main.insertBefore(box, main.firstChild);
    }
    var p = document.createElement("p");
    p.setAttribute("role", "alert");
    p.className = "flash-error";
    p.textContent = text;
    box.appendChild(p);
  }

  function replaceContent(target, nodes) {
    if (typeof target.replaceChildren === "function") {
      target.replaceChildren.apply(target, nodes);
    } else {
      while (target.firstChild) {
        target.removeChild(target.firstChild);
      }
      for (var i = 0; i < nodes.length; i++) {
        target.appendChild(nodes[i]);
      }
    }
    return nodes;
  }

  // Bring the first inserted/replaced element that has content into view and
  // move focus to it so screen-reader users hear the result.
  function revealResult(nodes) {
    var el = null;
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (n.nodeType === 1 && n.isConnected && n.textContent.trim() !== "") {
        el = n;
        break;
      }
    }
    if (!el) return;
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
    var reduced = window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    try {
      el.focus({ preventScroll: true });
    } catch (e) {
      el.focus();
    }
    if (typeof el.scrollIntoView === "function") {
      try {
        el.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "nearest" });
      } catch (e) {
        el.scrollIntoView();
      }
    }
  }

  // Append mode (form attribute data-partial-mode="append"): new nodes are added
  // after the existing content. Server fragments may include elements marked
  // data-replace with an id; such an element replaces the page element with the
  // same id (wherever it lives), so messages and counters never go stale. Other
  // elements whose id already exists in the target are skipped to avoid duplicates.
  function appendContent(target, nodes) {
    var inserted = [];
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      if (node.nodeType === 3 && node.textContent.trim() === "") continue;
      if (node.nodeType === 1 && node.id) {
        var existing = document.getElementById(node.id);
        if (node.hasAttribute("data-replace")) {
          if (existing && existing.parentNode) {
            existing.parentNode.replaceChild(node, existing);
            inserted.push(node);
            continue;
          }
        } else if (existing) {
          continue;
        }
      }
      target.appendChild(node);
      inserted.push(node);
    }
    return inserted;
  }

  function setButtonFallback(button) {
    if (!button) return;
    button.setAttribute("data-loading", "true");
    button.textContent = "Processing\u2026";
  }

  function clearButtonFallback(button, originalText) {
    if (!button || button.getAttribute("data-loading") !== "true") return;
    button.removeAttribute("data-loading");
    button.textContent = originalText;
  }

  function startOverlay(button) {
    try {
      timerHandle = setTimeout(function () {
        timerHandle = null;
        try {
          var overlay = document.getElementById("loading-overlay");
          if (!overlay) throw new Error("no overlay");
          overlay.classList.add("is-active");
        } catch (e) {
          setButtonFallback(button);
        }
      }, OVERLAY_DELAY_MS);
    } catch (e) {
      setButtonFallback(button);
    }
  }

  function stopOverlay() {
    if (timerHandle !== null) {
      clearTimeout(timerHandle);
      timerHandle = null;
    }
    var overlay = document.getElementById("loading-overlay");
    if (overlay) overlay.classList.remove("is-active");
  }

  function submitPartial(form, target, event) {
    var button = event.submitter ||
      form.querySelector('button[type="submit"], input[type="submit"], button:not([type])');
    var originalText = button ? button.textContent : "";
    var data;
    try {
      data = event.submitter ? new FormData(form, event.submitter) : new FormData(form);
    } catch (e) {
      data = new FormData(form);
    }
    var headers = { "X-CSRFToken": csrfToken(), "X-Requested-With": "fetch" };

    // Disable the submit button while in flight (prevents double submits).
    // Disabled after FormData is built, so the submitter's value was captured.
    function setBusy(busy) {
      if (button) button.disabled = busy;
    }
    setBusy(true);
    startOverlay(button);

    fetch(form.getAttribute("action") || window.location.href, {
      method: "POST",
      headers: headers,
      body: data,
      credentials: "same-origin"
    })
      .then(function (response) {
        // A redirect means the server moved the user to another page: follow it.
        if (response.redirected) {
          window.location.assign(response.url);
          return null;
        }
        return response.text().then(function (text) {
          if (response.ok) return text;
          // 4xx responses carrying an HTML fragment are validation messages: show them.
          var type = response.headers.get("Content-Type") || "";
          if (response.status >= 400 && response.status < 500 &&
              type.indexOf("text/html") !== -1 && text.trim() !== "") {
            return text;
          }
          throw new Error("HTTP " + response.status);
        });
      })
      .then(function (text) {
        if (text === null) return;
        var doc = new DOMParser().parseFromString(text, "text/html");
        var nodes = Array.prototype.slice.call(doc.body.childNodes);
        var inserted;
        if (form.getAttribute("data-partial-mode") === "append") {
          inserted = appendContent(target, nodes);
        } else {
          inserted = replaceContent(target, nodes);
        }
        if (form.isConnected && form.hasAttribute("data-reset") ) form.reset();
        stopOverlay();
        clearButtonFallback(button, originalText);
        setBusy(false);
        revealResult(inserted);
      })
      .catch(function () {
        stopOverlay();
        clearButtonFallback(button, originalText);
        setBusy(false);
        showError(ERROR_TEXT);
      });
  }

  function onSubmit(event) {
    var form = event.target;
    if (!form || !form.getAttribute || !form.hasAttribute("data-partial-target")) return;
    var target = document.querySelector(form.getAttribute("data-partial-target"));
    // No target found: let the browser do a normal form post.
    if (!target) return;
    event.preventDefault();
    submitPartial(form, target, event);
  }

  document.addEventListener("DOMContentLoaded", function () {
    // Delegated so forms inserted by partial updates keep working.
    document.addEventListener("submit", onSubmit);
  });
})();
