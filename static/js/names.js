// The list of names on the day (attendance/who_came.html). It gets shorter while someone types a name or an ID, and Enter
// ticks the one who is left, so a row of ID numbers can be typed in one after the other. An ID or an email that nobody on the
// list has goes along to the page that adds someone. Where anyone can just come, the box takes ID numbers: whoever has one goes
// on the list right away. Without a connection the ticks and the numbers wait on the phone.
(function () {
  "use strict";
  var box = document.querySelector("[data-find]");
  if (!box) return;
  var says = document.querySelector("[data-find-says]"), onlyMissing = document.querySelector("[data-only-missing]");
  var add = document.querySelector("[data-find-add]"), addPage = add.getAttribute("href"), start = says.textContent;
  var takesIds = box.closest("[data-takes-ids]"), refused = document.querySelector("[data-refused]");

  function say(words, isWrong) {
    says.textContent = words;
    says.parentNode.classList.toggle("is-wrong", !!isWrong);
    add.hidden = true;
  }
  function offerToAdd() {
    var typed = box.value.trim();
    say("Nobody on the list matches.");
    add.href = /[\d@]/.test(typed) ? addPage + "?id=" + encodeURIComponent(typed) : addPage;
    add.hidden = false;
  }
  function all() { return Array.prototype.slice.call(document.querySelectorAll("#names [data-name]")); }
  function isHere(row) { return row.querySelector(".tick").getAttribute("aria-pressed") === "true"; }

  function areIds(typed) { return takesIds && /^\d[\d\s,;]*$/.test(typed); }

  // Whose ID it is, or everyone whose name, ID or team has each of the typed words in it. Where ID numbers go on the list, the
  // others stay in sight while a new one is typed.
  function found() {
    var typed = box.value.trim().toLowerCase(), words = typed.split(/\s+/), rows = all();
    var exact = rows.filter(function (row) { return typed && row.dataset.id.toLowerCase() === typed; });
    if (exact.length) return exact;
    if (areIds(typed)) return rows;
    return rows.filter(function (row) {
      return words.every(function (word) { return row.dataset.name.indexOf(word) > -1; });
    });
  }
  function shorten() {
    var left = found();
    all().forEach(function (row) {
      row.hidden = left.indexOf(row) < 0 || (!box.value.trim() && onlyMissing && onlyMissing.checked && isHere(row));
    });
    document.querySelectorAll("#names [data-group]").forEach(function (group) { group.hidden = !group.querySelector("[data-name]:not([hidden])"); });
    return left;
  }
  function clear() { box.value = ""; shorten(); }

  // The one who is meant, if that is clear.
  function theOne(left) {
    var typed = box.value.trim();
    return typed && left.length === 1 && (!areIds(typed) || left[0].dataset.id === typed) ? left[0] : null;
  }

  box.addEventListener("input", function () {
    var typed = box.value.trim(), left = shorten(), one = theOne(left);
    if (one && isHere(one)) say(one.dataset.who + " is here already.");
    else if (one) say(takesIds ? one.dataset.who + " has no tick yet." : "Enter ticks " + one.dataset.who + ".");
    else if (!typed || areIds(typed)) say(start);
    else if (left.length) say(left.length + " people match.");
    else offerToAdd();
  });
  function enter(e) {
    e.preventDefault();
    var typed = box.value.trim(), one = theOne(found());
    if (one && isHere(one)) { say(one.dataset.who + " is here already."); clear(); }
    else if (one) one.querySelector(".tick").click();
    else if (areIds(typed)) putOnTheList(typed);
    else if (takesIds && !add.hidden) add.click();
  }
  box.addEventListener("keydown", function (e) { if (e.key === "Enter") enter(e); });
  if (takesIds) {
    takesIds.addEventListener("submit", function (e) { enter(e); box.focus(); });
    // Numbers from a sheet or a chat come one below the other, and a box of one line leaves out the breaks between them.
    box.addEventListener("paste", function (e) {
      var pasted = e.clipboardData.getData("text").trim();
      if (!/\n/.test(pasted)) return;
      e.preventDefault();
      box.value = pasted.replace(/\s+/g, " ");
      box.dispatchEvent(new Event("input"));
    });
  }
  if (onlyMissing) onlyMissing.addEventListener("change", shorten);

  // Why some of them couldn't be saved. It stays until someone has read it, also when the next number is typed already.
  function tell(whys) {
    whys.forEach(function (why) { refused.querySelector("ul").appendChild(document.createElement("li")).textContent = why; });
    refused.hidden = false;
  }
  refused.querySelector("button").addEventListener("click", function () {
    refused.querySelector("ul").textContent = "";
    refused.hidden = true;
    box.focus();
  });
  function buzz() { if (navigator.vibrate) navigator.vibrate(60); }

  // By now the button that was pressed has made way for its new self, so the event comes from the page around it.
  document.body.addEventListener("htmx:afterRequest", function (e) {
    var pressed = e.detail.requestConfig.elt, row = pressed.closest("[data-name]"), group = pressed.closest("[data-group]");
    if (!(row || group) || !e.detail.successful) return;
    var isTick = !row || e.detail.requestConfig.parameters.here === "1", isGone = row && !document.getElementById(row.id);
    say((row ? row.dataset.who : "Everyone in " + group.dataset.group)
      + (isTick ? " is here." : isGone ? " is off the list." : " has no tick any more."));
    if (isTick) buzz();
    clear();
  });
  // The list comes again every half minute with the ticks of the other volunteers, unless a tick of this one is on its way.
  document.body.addEventListener("htmx:beforeSwap", function (e) {
    if (e.target.id === "names" && document.querySelector("#names .htmx-request")) e.detail.shouldSwap = false;
  });
  document.body.addEventListener("htmx:afterSettle", function (e) {
    if (e.target.id !== "names") return;
    shorten();
    showWaiting();
  });
  document.body.addEventListener("htmx:responseError", function (e) {
    var status = e.detail.xhr.status;
    if (e.target === waits) { if (status < 500) notTaken(); else lost(e); }
    else if (e.target === refresher) return;
    else if (status >= 502 && status <= 504) lost(e);  // the website is being started again
    else say("That didn't work. Load the page again.", true);
  });

  // Without a connection a tick waits on this phone, on a shelf in localStorage: "ticks", who made it, and the address it goes
  // to. There it is {the id of a place: [1 or 0, when, the name]}, and an ID number that was typed is {"#" and the number: the
  // same}. All of a shelf goes together once the connection is back, or when that person opens this page or the page of another
  // list again. Typed numbers always go by way of the shelf, so that none is lost however fast they come.
  var refresher = document.querySelector("[data-refresh]"), waits = document.querySelector("[data-waiting]");
  var shelf = "ticks " + waits.getAttribute("data-waiting"), mine = shelf.slice(0, shelf.lastIndexOf(" ") + 1);
  var onItsWay = null, stuck = {};  // stuck: the shelves that the website didn't take
  var isCutOff = Object.keys(read(shelf)).length > 0, AT_ONCE = 50;

  function read(from) { try { return JSON.parse(localStorage.getItem(from)) || {}; } catch (e) { return {}; } }
  function write(to, ticks) {
    if (Object.keys(ticks).length) localStorage.setItem(to, JSON.stringify(ticks)); else localStorage.removeItem(to);
  }
  function nextShelf() {
    try { return Object.keys(localStorage).filter(function (key) { return key.indexOf(mine) === 0 && !stuck[key]; })[0]; } catch (e) { return null; }
  }
  function placeOf(row) { return row.id.replace("name-", ""); }
  function namesOf(ticks) { return Object.keys(ticks).map(function (place) { return ticks[place][2]; }).join(", "); }

  function showWaiting() {
    var ticks = read(shelf), many = Object.keys(ticks).length;
    all().forEach(function (row) {
      var button = row.querySelector(".tick"), tick = ticks[placeOf(row)];
      if (!row.dataset.saved) row.dataset.saved = button.getAttribute("aria-pressed");
      button.setAttribute("aria-pressed", tick ? String(tick[0] === 1) : row.dataset.saved);
      row.classList.toggle("is-waiting", !!tick);
    });
    waits.hidden = !many || !(isCutOff || stuck[shelf]);
    waits.textContent = stuck[shelf] ? "The website didn't take these, so tell an organiser: " + namesOf(ticks) + "."
      : many + (takesIds ? " ID number" : " tick") + (many === 1 ? " waits" : "s wait")
        + " on this phone for the internet. Keep this page open, or open it again later.";
  }
  function putOnTheList(typed) {
    var ticks = read(shelf), ids = typed.match(/\d+/g);
    ids.forEach(function (id) { ticks["#" + id] = [1, Date.now(), id]; });
    try { write(shelf, ticks); } catch (why) { return say("This phone can't keep the number. Load the page again.", true); }
    say(ids.length > 1 ? ids.length + " numbers are on their way." : ids[0] + " is on its way.");
    clear();
    showWaiting();
    send();
  }
  function lost(e) {
    var asked = e.detail.requestConfig, row = asked.elt.closest("[data-name]"), group = asked.elt.closest("[data-group]");
    if (asked.elt === refresher) return;
    isCutOff = true;
    if (!row && !group) { say(start); return showWaiting(); }
    var isTick = !row || asked.parameters.here === "1", ticks = read(shelf);
    (row ? [row] : all().filter(function (one) { return group.contains(one) && !isHere(one); })).forEach(function (one) {
      ticks[placeOf(one)] = [isTick ? 1 : 0, Date.now(), one.dataset.who];
    });
    try { write(shelf, ticks); } catch (why) { return say("No connection. That tick is not saved: try again.", true); }
    showWaiting();
    say((row ? row.dataset.who : "Everyone in " + group.dataset.group) + (isTick ? " is here." : " has no tick any more."));
    clear();
  }
  document.body.addEventListener("htmx:sendError", lost);
  document.body.addEventListener("htmx:timeout", lost);
  // Another tap on a name whose tick still waits takes that back, and nothing needs to be sent.
  document.body.addEventListener("htmx:confirm", function (e) {
    var row = e.target.closest("[data-name]"), ticks = read(shelf);
    if (!row || !ticks[placeOf(row)]) return;
    e.preventDefault();
    delete ticks[placeOf(row)];
    write(shelf, ticks);
    showWaiting();
    say(row.dataset.who + (isHere(row) ? " is here." : " has no tick any more."));
  });

  function send() {
    var from = nextShelf(), ticks = from && read(from), now = Date.now(), some = {};
    if (!from || onItsWay) return;
    var sent = Object.keys(ticks).slice(0, AT_ONCE).map(function (place) {
      some[place] = ticks[place];
      return [place, ticks[place][0], Math.max(0, Math.round((now - ticks[place][1]) / 1000))].join(":");
    });
    onItsWay = { from: from, ticks: some };
    htmx.ajax("POST", from.slice(mine.length), { source: waits, swap: "none", values: { ticks: sent.join(",") } }).then(back, back);
  }
  function back() {
    var isSaved = onItsWay.isSaved;
    onItsWay = null;
    if (isSaved) send();  // whatever came in the meantime
  }
  // The answer says who is here now, and who couldn't get a tick. A name that was tapped in the meantime stays for the next time.
  document.body.addEventListener("ticks-sent", function (e) {
    var left = read(onItsWay.from), hereNow = e.detail.says;
    Object.keys(onItsWay.ticks).forEach(function (place) {
      if (String(left[place]) === String(onItsWay.ticks[place])) delete left[place];
    });
    write(onItsWay.from, left);
    onItsWay.isSaved = true;
    if (e.detail.refused.length) tell(e.detail.refused);
    if (hereNow) { say(hereNow); buzz(); }
    else if (e.detail.refused.length) say(start);
    else if (onItsWay.from === shelf) say("The internet is back, and every tick is saved.");
    isCutOff = false;
    htmx.trigger(refresher, "again");
  });
  function notTaken() {
    stuck[onItsWay.from] = true;
    if (onItsWay.from === shelf) { say(start); showWaiting(); }
    else say("The website didn't take the ticks of another list, so tell an organiser: " + namesOf(onItsWay.ticks) + ".", true);
  }
  window.addEventListener("online", send);
  setInterval(send, 10000);
  showWaiting();
  send();
})();
