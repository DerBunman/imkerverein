// Store navigation preferences locally; authorization is always server-side.
const portal = document.querySelector(".portal[data-account]");
if (portal) {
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
