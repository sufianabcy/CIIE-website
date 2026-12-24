// Marks that save themselves: a judge's mark sheet (judging/mark_sheet.html), and the list of their teams (judging/your_teams.html).
//
// After every change the whole mark sheet goes on a shelf in localStorage: "marks", who gives them, and the address they go to.
// There it is {marks: the boxes as a form sends them, team: its name, at: when, after: when the website had saved the sheet before
// that}. From there it is sent, and once the website has saved it the shelf is empty again. Without a connection it waits, and goes
// as soon as there is one and that person has one of these pages open. Times are in microseconds, by the clock of the website.
(function () {
  "use strict";
  var script = document.currentScript, mine = "marks " + script.getAttribute("data-marks-of") + " ";
  var clockAhead = Date.now() - script.getAttribute("data-now") / 1000;  // this device's clock, in milliseconds
  var TOO_OLD = 14 * 24 * 60 * 60 * 1e6, TRY_AGAIN = 10000, PATIENCE = 20000;
  var isSending = false, isCutOff = false, stuck = {};  // stuck: why the website didn't take what is on a shelf
  var memory = {};  // the shelves of a browser that keeps nothing in localStorage

  function now() { return Math.round((Date.now() - clockAhead) * 1000); }
  function read(from) { try { return JSON.parse(memory[from] || localStorage.getItem(from)); } catch (e) { return null; } }
  function put(on, kept) {
    try { localStorage.setItem(on, JSON.stringify(kept)); } catch (e) { memory[on] = JSON.stringify(kept); }
  }
  function clear(which) {
    delete memory[which];
    try { localStorage.removeItem(which); } catch (e) { /* it was in memory only */ }
  }
  function shelves() {
    var keys = Object.keys(memory);
    try { keys = keys.concat(Object.keys(localStorage)); } catch (e) { /* then there are only those */ }
    return keys.filter(function (key) { return key.indexOf(mine) === 0; });
  }
  function onPage(shelf) { return document.querySelector('[data-shelf="' + shelf.slice(mine.length) + '"]'); }

  // A shelf that is left from before stays if its marks are newer than what the website has.
  shelves().forEach(function (shelf) {
    var kept = read(shelf), here = onPage(shelf), savedAt = here && here.getAttribute("data-saved-at");
    var isNewer = kept && now() - kept.at < TOO_OLD && (!here || kept.after === savedAt || kept.at > Number(savedAt));
    if (!isNewer || (here && here.hasAttribute("data-is-submitted"))) clear(shelf);
  });

  function send() {
    var shelf = shelves().filter(function (each) { return !stuck[each]; })[0];
    if (isSending || !shelf) return;
    var kept = read(shelf), wait = new AbortController(), patience = setTimeout(function () { wait.abort(); }, PATIENCE);
    isSending = true;
    fetch(shelf.slice(mine.length), {
      method: "POST", body: kept.marks, redirect: "manual", signal: wait.signal,
      headers: {
        "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded",
        "X-CSRFToken": JSON.parse(document.body.getAttribute("hx-headers"))["X-CSRFToken"]
      }
    }).then(function (answer) { return hear(shelf, kept, answer); }).then(function () { isCutOff = false; }, function () { isCutOff = true; })
      .then(function () {
        clearTimeout(patience);
        isSending = false;
        show();
        if (!isCutOff) send();  // what changed in the meantime, or the next shelf
      });
  }
  function hear(shelf, kept, answer) {
    if (answer.status >= 502 && answer.status <= 504) throw new Error("The website is being started again.");
    if (answer.type === "opaqueredirect") stuck[shelf] = "You are signed out.";
    else if (answer.status === 403) stuck[shelf] = "Load the page again.";
    else if (answer.status === 404) stuck[shelf] = "This team is not yours to mark any more.";
    else if ([200, 409, 422].indexOf(answer.status) < 0) stuck[shelf] = "Something went wrong on the website.";
    else return answer.json().then(function (said) {
      var here = onPage(shelf), left = read(shelf);
      if (!answer.ok) {
        stuck[shelf] = said.why;
        if (said.is_submitted) clear(shelf);
        return;
      }
      if (here) here.setAttribute("data-saved-at", said.saved_at);
      if (left.at === kept.at) clear(shelf);
      else { left.after = said.saved_at; put(shelf, left); }
    });
  }

  // --- A mark sheet

  var form = document.querySelector("form[data-shelf]"), says = document.querySelector("[data-says]");
  var own = form && mine + form.getAttribute("data-shelf"), isOpen = !!says && !form.querySelector("fieldset").disabled;
  var latest = "", soon = 0;  // what is on the shelf or saved already, and when it goes

  function lines(which) {
    return Array.prototype.filter.call(form.querySelectorAll(".mark-field"), function (line) {
      return !!line.querySelector(".star-input:checked, [data-typed]") === which;
    });
  }
  function tell(words, isWrong) {
    says.hidden = false;
    says.textContent = words;
    says.classList.toggle("is-wrong", !!isWrong);
  }
  function tellHowItStands() {
    var left = lines(false).length;
    if (stuck[own]) {
      tell("Not saved. " + stuck[own] + (read(own) ? " Your marks are kept on this device." : ""), true);
      if (stuck[own] === "You are signed out.") says.insertAdjacentHTML("beforeend", ' <a href="">Sign in again</a>');
    } else if (read(own) && isCutOff) {
      tell("No internet. " + (memory[own] ? "Keep this page open: your marks are only here." : "Your marks are kept on this device, and saved when it is back."), true);
    } else if (read(own)) tell("Saving…");
    else if (!lines(true).length) tell("Every star is saved at once.");
    else tell(left ? "Saved. " + left + (left === 1 ? " line has" : " lines have") + " no stars yet." : "Saved. Submit the marks when you are done.");
  }
  function inTheForm() {
    var marks = new URLSearchParams(new FormData(form));
    marks.delete("csrfmiddlewaretoken");
    return marks.toString();
  }
  function keep(sendAfter) {
    if (inTheForm() === latest) return;
    latest = inTheForm();
    put(own, { marks: latest, team: form.getAttribute("data-team"), at: now(), after: form.getAttribute("data-saved-at") });
    delete stuck[own];
    show();
    clearTimeout(soon);
    soon = setTimeout(send, sendAfter);
  }
  function putBack(marks) {
    var kept = new URLSearchParams(marks);
    Array.prototype.forEach.call(form.elements, function (box) {
      if (!box.name || box.type === "hidden" || box.type === "submit") return;
      if (box.type === "radio" || box.type === "checkbox") box.checked = kept.getAll(box.name).indexOf(box.value) > -1;
      else box.value = kept.get(box.name) || "";
    });
    form.dispatchEvent(new Event("change"));  // the stars add up again (stars.js)
  }

  if (says && read(own)) putBack(read(own).marks);
  if (isOpen) {
    latest = inTheForm();
    form.addEventListener("change", function (e) {
      var line = e.target.closest(".mark-field");
      if (line) line.classList.remove("is-missing");
      keep(300);
    });
    form.addEventListener("input", function (e) { if (e.target.matches("textarea, input[type=number]")) keep(900); });
    form.querySelector('[name="submit"]').addEventListener("click", function (e) {
      var missing = lines(false);
      if (!missing.length) {
        if (!window.confirm("Submit these marks? You won't be able to change them afterwards.")) e.preventDefault();
        return;
      }
      e.preventDefault();
      missing.forEach(function (line) { line.classList.add("is-missing"); });
      missing[0].scrollIntoView({ block: "center" });
      missing[0].querySelector(".star-input").focus({ preventScroll: true });
      tell(missing.length === 1 ? "One line still needs its stars." : missing.length + " lines still need their stars.", true);
    });
  } else if (says && read(own)) {
    stuck[own] = "The round is closed.";
    tell("These marks are only on this device: the round closed before they got to the website. Show them to the organisers.", true);
  }
  document.querySelectorAll("[data-open-on-laptop]").forEach(function (part) { part.open = window.matchMedia("(min-width: 992px)").matches; });

  // --- The list of teams

  var waits = document.querySelector("[data-waits]");

  function tellWhoWaits() {
    var kept = shelves(), refused = kept.filter(function (shelf) { return stuck[shelf]; })[0];
    document.querySelectorAll("a[data-shelf]").forEach(function (row) {
      var state = row.querySelector("[data-state]"), isWaiting = kept.indexOf(mine + row.getAttribute("data-shelf")) > -1;
      if (!state || !(isWaiting || row.classList.contains("is-waiting"))) return;
      row.classList.toggle("is-waiting", isWaiting);
      state.className = "tag tag-amber";
      state.textContent = isWaiting ? "Not sent yet" : "Not submitted";
    });
    waits.hidden = !refused && !(kept.length && isCutOff);
    if (refused) waits.textContent = "Your marks for " + read(refused).team + " are only on this device. " + stuck[refused] + " Tell the organisers if you need help.";
    else waits.textContent = "No internet. Your marks for " + kept.map(function (shelf) { return read(shelf).team; }).join(", ") + " wait on this device. Keep this page open, or open it again later.";
  }

  function show() {
    if (isOpen) tellHowItStands();
    else if (waits) tellWhoWaits();
  }
  window.addEventListener("online", send);
  setInterval(send, TRY_AGAIN);
  show();
  send();
})();
