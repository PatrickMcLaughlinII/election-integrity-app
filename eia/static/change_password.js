// Change password page. The password fields are rendered read-only so the browser does not auto-fill a saved
// (possibly old) password into them. A field becomes editable when the user clicks or tabs into it.
(function () {
  "use strict";
  document.querySelectorAll("input[data-unlock]").forEach(function (input) {
    function unlock() { input.removeAttribute("readonly"); }
    input.addEventListener("focus", unlock);
    input.addEventListener("pointerdown", unlock);
    input.addEventListener("keydown", unlock);
  });
  document.querySelectorAll("input[data-show]").forEach(function (box) {
    box.addEventListener("change", function () {
      var field = document.getElementById(box.getAttribute("data-show"));
      if (field) { field.type = box.checked ? "text" : "password"; }
    });
  });
})();
