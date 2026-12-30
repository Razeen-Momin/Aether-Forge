(function () {
  // Remembers the visitor's choice: "dark", "light", or "system" (follow the
  // device). The page always gets a plain data-theme="dark" or "light".
  const STORAGE_KEY = "af-theme";
  const media = window.matchMedia
    ? window.matchMedia("(prefers-color-scheme: light)")
    : null;

  function readPreference() {
    let saved = null;
    try {
      saved = localStorage.getItem(STORAGE_KEY);
    } catch (error) {
      /* storage blocked: use the default */
    }
    return saved === "light" || saved === "system" ? saved : "dark";
  }

  function resolve(preference) {
    if (preference === "system") {
      return media && media.matches ? "light" : "dark";
    }
    return preference;
  }

  function apply(preference) {
    document.documentElement.setAttribute("data-theme", resolve(preference));
  }

  let preference = readPreference();
  let button = null;

  function refreshIcon() {
    if (!button) return;
    const theme = document.documentElement.getAttribute("data-theme");
    button.textContent = theme === "light" ? "🌙" : "☀️";
  }

  // Apply immediately so the page doesn't flash the wrong theme
  apply(preference);

  // "Match my device": follow the device when it switches
  if (media) {
    const onSystemChange = () => {
      if (preference === "system") {
        apply("system");
        refreshIcon();
      }
    };
    if (media.addEventListener)
      media.addEventListener("change", onSystemChange);
    else if (media.addListener) media.addListener(onSystemChange);
  }

  // Another tab changed the theme
  window.addEventListener("storage", (event) => {
    if (event.key === STORAGE_KEY) {
      preference = readPreference();
      apply(preference);
      refreshIcon();
    }
  });

  // Used by the Settings page
  window.AFTheme = {
    get() {
      return preference;
    },
    set(next) {
      preference = next === "light" || next === "system" ? next : "dark";
      try {
        localStorage.setItem(STORAGE_KEY, preference);
      } catch (error) {
        /* storage blocked: the change lasts until the page is closed */
      }
      apply(preference);
      refreshIcon();
    },
  };

  document.addEventListener("DOMContentLoaded", function () {
    button = document.getElementById("themeToggle");
    if (!button) return;

    // The header button switches between dark and light
    button.addEventListener("click", function () {
      const current = document.documentElement.getAttribute("data-theme");
      window.AFTheme.set(current === "light" ? "dark" : "light");
    });

    refreshIcon();
  });
})();
