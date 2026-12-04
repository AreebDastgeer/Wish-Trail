/* Wires the Ouija board into the invitation form. Without JS the plain text input remains. */
document.addEventListener("DOMContentLoaded", function () {
  var form = document.getElementById("invitation-form");
  var container = document.getElementById("ouija-board");
  var fallback = document.getElementById("alias-fallback");
  var label = document.getElementById("alias-label");
  if (!form || !container || !fallback || typeof OuijaBoard === "undefined") {
    return;
  }

  // Replace the fallback text input with a hidden alias field fed by the board.
  fallback.parentNode.removeChild(fallback);
  label.hidden = false;
  var hidden = document.createElement("input");
  hidden.type = "hidden";
  hidden.name = "alias";
  hidden.value = "";
  form.appendChild(hidden);

  var confirm = document.createElement("button");
  confirm.type = "submit";
  confirm.className = "ouija-confirm";
  confirm.textContent = "Confirm name";
  confirm.disabled = true;

  var board = new OuijaBoard(container, function (value) {
    hidden.value = value;
    confirm.disabled = value.trim().length === 0;
  });
  form.appendChild(confirm);

  form.addEventListener("submit", function (e) {
    if (board.value.trim().length === 0) {
      e.preventDefault();
    }
  });
});
