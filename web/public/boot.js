(function () {
  try {
    var saved = localStorage.getItem("orbit.theme");
    if (saved === "dark") {
      document.documentElement.classList.add("dark");
      document.documentElement.style.backgroundColor = "#131917";
      var m = document.querySelector('meta[name="theme-color"]');
      if (m) m.setAttribute("content", "#131917");
    }
    var ua = navigator.userAgent || "";
    var isIOS = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    var syncStandalone = function () {
      var standalone = Boolean(navigator.standalone) || (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
      if (isIOS && standalone) document.documentElement.dataset.iosStandalone = "true";
      else delete document.documentElement.dataset.iosStandalone;
    };
    syncStandalone();
    if (window.matchMedia) {
      window.matchMedia("(display-mode: standalone)").addEventListener("change", syncStandalone);
    }
  } catch (e) {
    /* ignore storage/media errors */
  }
})();
