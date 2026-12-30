// settings.js
// Saves the user's preferences (theme aside) in this browser, and gives the
// Settings page and the editor one shared, safe way to read them.
//
// Usage:
//   const s = AFSettings.get();          // always a complete, valid object
//   AFSettings.set({ fov: 60 });         // change one or more values
//   AFSettings.reset();                  // back to the defaults
(function () {
  const STORAGE_KEY = "af-settings";

  const DEFAULTS = {
    // Workspace
    showGrid: true,
    autosave: true,
    autosaveSeconds: 2,
    snapOnStart: false,
    snapMove: 0.5,
    snapRotate: 15,
    snapScale: 0.1,
    // Camera and performance
    fov: 45,
    navSpeed: 1,
    smoothCamera: true,
    quality: "high",
    // New objects
    newObjectColor: "#8f82f5",
    newObjectGlow: 0,
    newObjectOpacity: 1,
  };

  const BOOLEANS = ["showGrid", "autosave", "snapOnStart", "smoothCamera"];

  // Values that must be one of a fixed list
  const CHOICES = {
    autosaveSeconds: [2, 5, 15],
    snapMove: [0.1, 0.25, 0.5, 1],
    snapRotate: [5, 15, 45, 90],
    snapScale: [0.05, 0.1, 0.25],
    quality: ["performance", "balanced", "high"],
  };

  // Values that can be anything between a minimum and a maximum
  const RANGES = {
    fov: [30, 80],
    navSpeed: [0.5, 2],
    newObjectGlow: [0, 1],
    newObjectOpacity: [0.1, 1],
  };

  // Pixel ratio the editor may use for each quality level
  const QUALITY_RATIO = { performance: 1, balanced: 1.5, high: 2 };

  // Anything stored in the browser could have been edited by hand, so every
  // value is checked and replaced with the default if it is not valid.
  function sanitize(input) {
    const source = input && typeof input === "object" ? input : {};
    const clean = { ...DEFAULTS };

    BOOLEANS.forEach((key) => {
      if (typeof source[key] === "boolean") clean[key] = source[key];
    });

    Object.keys(CHOICES).forEach((key) => {
      const list = CHOICES[key];
      const value = typeof list[0] === "number" ? Number(source[key]) : source[key];
      if (list.includes(value)) clean[key] = value;
    });

    Object.keys(RANGES).forEach((key) => {
      const [min, max] = RANGES[key];
      const value = Number(source[key]);
      if (source[key] !== null && source[key] !== "" && Number.isFinite(value)) {
        clean[key] = Math.min(max, Math.max(min, value));
      }
    });

    if (
      typeof source.newObjectColor === "string" &&
      /^#[0-9a-fA-F]{6}$/.test(source.newObjectColor)
    ) {
      clean.newObjectColor = source.newObjectColor.toLowerCase();
    }

    return clean;
  }

  function read() {
    try {
      return sanitize(JSON.parse(localStorage.getItem(STORAGE_KEY) || "null"));
    } catch (error) {
      return { ...DEFAULTS };
    }
  }

  function write(settings) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
      return true;
    } catch (error) {
      return false; // private mode or storage full
    }
  }

  window.AFSettings = {
    defaults: { ...DEFAULTS },
    choices: CHOICES,
    ranges: RANGES,
    qualityRatio: QUALITY_RATIO,

    get: read,

    set(patch) {
      const next = sanitize({ ...read(), ...patch });
      const saved = write(next);
      return { settings: next, saved };
    },

    reset() {
      try {
        localStorage.removeItem(STORAGE_KEY);
      } catch (error) {
        /* nothing to do */
      }
      return { ...DEFAULTS };
    },
  };
})();
