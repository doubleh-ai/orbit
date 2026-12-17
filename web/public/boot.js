(function () {
  // Stay usable if a deployment or interrupted connection lost the entry
  // script or stylesheet. React takes over from the static shell on success.
  function missingResource(event) {
    var el = event.target;
    if ((el instanceof HTMLScriptElement && el.type === "module" && el.src.startsWith(location.origin + "/assets/")) ||
        (el instanceof HTMLLinkElement && el.rel === "stylesheet" && el.href.startsWith(location.origin + "/assets/"))) {
      document.documentElement.dataset.launchError = "true";
    }
  }
  window.addEventListener("error", missingResource, true);
  window.addEventListener("load", function () {
    window.removeEventListener("error", missingResource, true);
  }, { once: true });
  // DOMContentLoaded waits for deferred scripts and may never fire on a stalled
  // connection. Intercept the retry now to keep the current hash and query.
  document.addEventListener("click", function retry(event) {
    if (!(event.target instanceof Element) || !event.target.closest("#orbit-launch a")) return;
    event.preventDefault();
    window.location.reload();
  });
  // Keep the static launch screen, tab icon and install links in sync even
  // before React is ready. Only the platform-neutral color goes into the URL.
  function syncBrand() {
    var dusk = document.documentElement.dataset.skin === "minimal";
    var prefix = dusk ? "/icons/dusk-" : "/icons/";
    var mark = dusk ? "/icons/dusk.svg?v=center" : "/favicon.svg?v=center";
    function set(selector, attribute, url) {
      var el = document.querySelector(selector);
      if (el && el.getAttribute(attribute) !== url) el.setAttribute(attribute, url);
    }
    set('link[rel="icon"][type="image/png"]', "href", prefix + "icon-32.png?v=center");
    set('link[rel="icon"][type="image/svg+xml"]', "href", mark);
    set('link[rel="apple-touch-icon"]', "href", prefix + "apple-touch-icon.png?v=center");
    set("#orbit-launch img", "src", mark);
    var color = document.querySelector('meta[name="theme-color"]')?.content;
    if (color && /^#[0-9a-f]{6}$/i.test(color)) {
      set('link[rel="manifest"]', "href", "/manifest.webmanifest?bg=" + color.slice(1));
    }
  }
  try {
    var language = localStorage.getItem("orbit.locale") || navigator.language;
    document.documentElement.lang = language.startsWith("zh") ? "zh-CN" : "en";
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
  syncBrand();
  var changes = new MutationObserver(syncBrand);
  changes.observe(document.documentElement, {attributeFilter: ["data-skin"]});
  var chromeColor = document.querySelector('meta[name="theme-color"]');
  if (chromeColor) changes.observe(chromeColor, {attributeFilter: ["content"]});
  // The blocking boot script runs in the head, before the launch image.
  var launch = new MutationObserver(function () {
    if (document.querySelector("#orbit-launch img")) {
      syncBrand();
      launch.disconnect();
    }
  });
  launch.observe(document.documentElement, {childList: true, subtree: true});
  document.addEventListener("DOMContentLoaded", function () { launch.disconnect(); }, {once: true});
})();
