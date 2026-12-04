document.addEventListener("DOMContentLoaded", function () {
  var message = document.getElementById("recovery-message");
  var token = window.location.hash.replace(/^#/, "");
  var csrf = document.querySelector('meta[name="csrf-token"]');

  function show(text) {
    if (message) {
      message.textContent = text;
    }
  }

  if (!token) {
    show("Session not found. Check that you opened your full recovery link.");
    return;
  }

  fetch("/return/verify", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": csrf ? csrf.getAttribute("content") : ""
    },
    body: JSON.stringify({ token: token })
  })
    .then(function (response) {
      // fetch follows the server's 302 to /journey; response.redirected tells
      // us verification succeeded even if the destination page itself is not ok.
      if (response.redirected || response.ok) {
        // Drop the token from the address bar and history before leaving.
        history.replaceState(null, "", window.location.pathname);
        window.location.assign(response.redirected ? response.url : "/journey");
        return;
      }
      if (response.status === 404) {
        show("Session not found. The link may be wrong or expired.");
      } else {
        show("Something went wrong. Please try again in a moment.");
      }
    })
    .catch(function () {
      show("Something went wrong. Please try again in a moment.");
    });
});
