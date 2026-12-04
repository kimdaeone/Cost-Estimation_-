(() => {
  const key = "takeoff.theme";
  const system = matchMedia("(prefers-color-scheme: dark)");
  const modes = ["light", "dark", "auto"];
  let mode = "auto";
  try {
    const saved = localStorage.getItem(key);
    if (modes.includes(saved)) mode = saved;
  } catch {}
  function apply() {
    document.documentElement.dataset.theme = mode === "auto" ? (system.matches ? "dark" : "light") : mode;
    for (const button of document.querySelectorAll("[data-theme-set]")) {
      button.setAttribute("aria-pressed", String(button.dataset.themeSet === mode));
    }
  }
  apply();
  system.addEventListener("change", apply);
  document.addEventListener("DOMContentLoaded", () => {
    apply();
    const tools = document.getElementById("tools");
    if (tools) {
      document.addEventListener("pointerdown", event => {
        if (tools.open && !tools.contains(event.target)) tools.open = false;
      });
      document.addEventListener("focusin", event => {
        if (tools.open && !tools.contains(event.target)) tools.open = false;
      });
      tools.addEventListener("keydown", event => {
        if (tools.open && event.key === "Escape") {
          tools.open = false;
          tools.querySelector("summary").focus();
          event.preventDefault();
        }
      });
    }
    for (const button of document.querySelectorAll("[data-theme-set]")) {
      button.onclick = () => {
        mode = button.dataset.themeSet;
        try { localStorage.setItem(key, mode); } catch {}
        apply();
      };
    }
  });
})();
