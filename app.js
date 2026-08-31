(function () {
  "use strict";

  function fallbackCopy(value) {
    var field = document.createElement("textarea");
    field.value = value;
    field.setAttribute("readonly", "");
    field.style.position = "fixed";
    field.style.opacity = "0";
    document.body.appendChild(field);
    field.select();
    var copied = document.execCommand("copy");
    field.remove();
    if (!copied) throw new Error("copy failed");
  }

  function copyText(value) {
    if (!navigator.clipboard || !window.isSecureContext) {
      fallbackCopy(value);
      return Promise.resolve();
    }

    var timeoutId;
    return Promise.race([
      navigator.clipboard.writeText(value),
      new Promise(function (_, reject) {
        timeoutId = window.setTimeout(function () {
          reject(new Error("clipboard timeout"));
        }, 800);
      }),
    ]).catch(function () {
      fallbackCopy(value);
    }).finally(function () {
      window.clearTimeout(timeoutId);
    });
  }

  document.querySelectorAll("[data-copy-target]").forEach(function (button) {
    button.addEventListener("click", function () {
      var target = document.getElementById(button.getAttribute("data-copy-target"));
      var value = target ? target.textContent.trim() : "";
      if (!value) return;

      copyText(value).then(function () {
        var original = button.textContent;
        button.textContent = "已复制";
        window.setTimeout(function () { button.textContent = original; }, 1600);
      }).catch(function () {
        button.textContent = "复制失败";
      });
    });
  });

})();
