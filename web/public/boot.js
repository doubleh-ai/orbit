(function () {
  try {
    var savedTheme = localStorage.getItem("orbit.theme");
    var isDark = savedTheme === "dark";
    var pin = localStorage.getItem("orbit.skin_device_pin");
    var savedSkin = pin === "minimal" || pin === "companion" ? pin : localStorage.getItem("orbit.skin");
    var isMinimal = savedSkin === "minimal";
    var savedTone = localStorage.getItem("orbit.minimal_tone") === "stone" ? "stone" : "graphite";
    document.documentElement.dataset.skin = isMinimal ? "minimal" : "companion";
    document.documentElement.dataset.minimalTone = savedTone;
    document.documentElement.classList.toggle("dark", isDark);
    var bg = isMinimal
      ? (savedTone === "stone" ? (isDark ? "#131312" : "#faf8f5") : (isDark ? "#101114" : "#fafafa"))
      : (isDark ? "#131917" : "#faf8f3");
    document.documentElement.style.backgroundColor = bg;
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.setAttribute("content", bg);
    document.cookie = "orbit_ui_bg=" + encodeURIComponent(bg) + "; path=/; max-age=31536000; SameSite=Lax";
    var ua = navigator.userAgent || "";
    var isIOS = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    var isAndroid = !isIOS && /Android/i.test(ua);
    document.documentElement.dataset.platform = isIOS ? "ios" : isAndroid ? "android" : "desktop";
    var syncForm = function () {
      var w = window.innerWidth || 1280;
      document.documentElement.dataset.form = w >= 1081 ? "desktop" : w >= 640 ? "fold" : "phone";
    };
    syncForm();
    window.addEventListener("resize", syncForm, { passive: true });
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
