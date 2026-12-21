"use strict";

function preference(key) {
  try { return localStorage.getItem("replydesk."+key); } catch { return null; }
}
function remember(key, value) {
  try { localStorage.setItem("replydesk."+key,value); } catch {}
}

// Apply a saved preference before the stylesheet paints the inbox.
const systemTheme = matchMedia("(prefers-color-scheme: dark)");
let theme = preference("theme");
function applyTheme() {
  const dark = theme ? theme==="dark" : systemTheme.matches;
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const button = document.getElementById("theme");
  if(button) {
    button.setAttribute("aria-pressed",String(dark));
    button.title = dark ? "Switch to light theme" : "Switch to dark theme";
    button.replaceChildren(icon(dark ? "sun" : "moon"));
  }
}
applyTheme();
systemTheme.addEventListener("change",applyTheme);
