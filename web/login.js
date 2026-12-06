// The login page: the only page a device without a session sees. The right member key sets the
// session cookie, then the page reloads into the app at the same address.

const form = /** @type {HTMLFormElement} */ (document.querySelector("#login form"));
const input = /** @type {HTMLInputElement} */ (form.querySelector("input"));
const button = /** @type {HTMLButtonElement} */ (form.querySelector("button"));
const error = /** @type {HTMLElement} */ (form.querySelector("[role=alert]"));

/** @param {number} status */
function why(status) {
  if (status === 401) return "That key is not right.";
  if (status === 429) return "Another login is being checked. Wait a moment and try again.";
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
