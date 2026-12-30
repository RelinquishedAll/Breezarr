// The sign-in page: sends the username and password, then loads the real page.
"use strict";

const $ = id => document.getElementById(id);

// Over the network the password travels unencrypted. Say so, unless this is the computer itself (or a tunnel).
const here = ["127.0.0.1", "localhost", "[::1]"].includes(location.hostname);
$("plain").hidden = here || location.protocol === "https:";

$("form").onsubmit = async event => {
  event.preventDefault();
  $("error").textContent = "";
  $("signin").disabled = true;
  try {
    const response = await fetch("/login", {
      method: "POST",
      // The extra header cannot be sent by a form on another website, which keeps this request ours.
      headers: { "Content-Type": "application/json", "X-Breezarr": "1" },
      body: JSON.stringify({ user: $("user").value, password: $("pass").value }),
    });
    let reply = {};
    try { reply = await response.json(); } catch (e) { /* no body: the status decides */ }
    if (response.ok) return location.reload();
    $("error").textContent = reply.error || "Sign-in failed (" + response.status + ").";
    $("pass").value = "";
    $("pass").focus();
  } catch (e) {
    $("error").textContent = "Could not reach Breezarr. Is it still running?";
  }
  $("signin").disabled = false;
};
