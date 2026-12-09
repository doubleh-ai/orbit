(function () {
  try {
    var savedTheme = localStorage.getItem("orbit.theme");
    var isDark = savedTheme === "dark";
    var pin = localStorage.getItem("orbit.skin_device_pin");
    var savedSkin = pin === "minimal" || pin === "companion" ? pin : localStorage.getItem("orbit.skin");
    var isMinimal = savedSkin === "minimal";
    document.documentElement.dataset.skin = isMinimal ? "minimal" : "companion";
    document.documentElement.classList.toggle("dark", isDark);
    var bg = isMinimal ? (isDark ? "#0f1115" : "#f6f7f9") : (isDark ? "#131917" : "#faf8f3");
    document.documentElement.style.backgroundColor = bg;
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.setAttribute("content", bg);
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
