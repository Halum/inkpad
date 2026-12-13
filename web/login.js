// The login page: the only page a device without a session sees. The right member key sets the
// session cookie, then the page reloads into the app at the same address.

// Bug #128: this page reloads into the app at the same address, and the browser would put back this
// page's scroll (0) over the position the app restores for a sheet. Nothing here needs it restored.
history.scrollRestoration = "manual";

const form = /** @type {HTMLFormElement} */ (document.querySelector("#login form"));
const input = /** @type {HTMLInputElement} */ (form.querySelector("input"));
const button = /** @type {HTMLButtonElement} */ (form.querySelector("button"));
const error = /** @type {HTMLElement} */ (form.querySelector("[role=alert]"));

/** @param {number} status */
function why(status) {
  if (status === 401) return "That key is not right.";
  return "Could not log in" + (status ? " (" + status + ")" : "") + ". Try again.";
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  button.disabled = true;
  let status = 0;
  try {
    const reply = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: input.value }) });
    status = reply.status;
  } catch {
    status = 0;
  }
  if (status === 200) {
    location.reload();
    return;
  }
  error.textContent = why(status);
  error.hidden = false;
  button.disabled = false;
  input.select();
});

/** Show the form once the page knows there is no live session to go back to. */
function ask() {
  document.querySelector("#login")?.classList.remove("checking");
  input.focus();
}

// Bug #121: a launch from outside the site (Android starts an installed web app from the launcher
// that way, as does a link in another app) holds back the SameSite=Strict cookie on its first
// load, so the server answers this page although the session is live. A request from this page is
// same-site and carries the cookie: when it finds the session, reload into the app. The stamp
// lets it try once per 10 s, so a browser that holds the cookie back on a reload too cannot loop.
// The form stays hidden while it asks, so a live session never flashes the key field; it shows
// after 3 s at the latest, should the request hang.
const RELAUNCH = "inkpad.relaunch";
if (Date.now() - Number(sessionStorage.getItem(RELAUNCH) || 0) > 10000) {
  const late = setTimeout(ask, 3000);
  fetch("/api/me").then((reply) => {
    if (!reply.ok) throw new Error(String(reply.status));
    clearTimeout(late);
    sessionStorage.setItem(RELAUNCH, String(Date.now()));
    location.reload();
  }).catch(() => {
    clearTimeout(late);
    ask();
  });
} else {
  ask();
}
