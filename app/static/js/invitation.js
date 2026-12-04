document.addEventListener("DOMContentLoaded", function () {
  var button = document.getElementById("copy-recovery-link");
  var input = document.getElementById("recovery-link");
  var status = document.getElementById("copy-status");
  if (!button || !input) {
    return;
  }
  button.addEventListener("click", function () {
    input.select();
    var done = function () { status.textContent = "Copied."; };
    var fail = function () { button.textContent = "Select the link above and copy it manually"; };
    var legacy = function () {
      try { input.select(); document.execCommand("copy") ? done() : fail(); } catch (e) { fail(); }
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try { navigator.clipboard.writeText(input.value).then(done, legacy); } catch (e) { legacy(); }
    } else {
      legacy();
    }
  });
});
