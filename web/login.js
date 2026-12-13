// The login page: the only page a device without a session sees. The right member key sets the
// session cookie, then the page reloads into the app at the same address.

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
input.focus();

// Bug #121: a launch from outside the site (Android starts an installed web app from the launcher
// that way, as does a link in another app) holds back the SameSite=Strict cookie on its first
// load, so the server answers this page although the session is live. A request from this page is
// same-site and carries the cookie: when it finds the session, reload into the app. The stamp
// lets it try once per 10 s, so a browser that holds the cookie back on a reload too cannot loop.
const RELAUNCH = "inkpad.relaunch";
if (Date.now() - Number(sessionStorage.getItem(RELAUNCH) || 0) > 10000) {
  fetch("/api/me").then((reply) => {
    if (!reply.ok) return;
    sessionStorage.setItem(RELAUNCH, String(Date.now()));
    location.reload();
  }, () => {});
}
