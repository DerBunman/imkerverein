// Store navigation preferences locally; authorization is always server-side.
const portal = document.querySelector(".portal[data-account]");
if (portal) {
  const menu = portal.querySelector("details.portal-menu");
  if (menu) {
    const mobile = window.matchMedia("(max-width: 850px)");
    const syncMenu = () => { menu.open = !mobile.matches; };
    syncMenu();
    mobile.addEventListener("change", syncMenu);
    window.addEventListener("pageshow", (event) => {
      if (event.persisted && mobile.matches) menu.open = false;
    });
    const sidebar = menu.closest(".portal-nav");
    sidebar.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && mobile.matches && menu.open) {
        event.preventDefault();
        menu.open = false;
        menu.querySelector("summary").focus();
      }
    });
  }
  for (const group of portal.querySelectorAll("details[data-group]")) {
    const key = "iv-portal:" + portal.dataset.account + ":" + group.dataset.group;
    try {
      if (!group.querySelector('[aria-current="page"]')) {
        const saved = localStorage.getItem(key);
        if (saved !== null) group.open = saved === "open";
      }
      group.addEventListener("toggle", () => {
        try {
          localStorage.setItem(key, group.open ? "open" : "closed");
        } catch {
          // Browser storage can be disabled. Native disclosure still works.
        }
      });
    } catch {
      // Native disclosure still works without browser storage.
    }
  }
}
