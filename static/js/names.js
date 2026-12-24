// The list of names on the day (attendance/who_came.html). It gets shorter while someone types a name or an ID, and Enter
// ticks the one who is left, so a row of ID numbers can be typed in one after the other. An ID or an email that nobody on the
// list has goes along to the page that adds someone. Without a connection the ticks wait on the phone.
(function () {
  "use strict";
  var box = document.querySelector("[data-find]");
  if (!box) return;
  var says = document.querySelector("[data-find-says]"), onlyMissing = document.querySelector("[data-only-missing]");
  var add = document.querySelector("[data-find-add]"), addPage = add.getAttribute("href"), start = says.textContent;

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

  // Whose ID it is, or everyone whose name, ID or team has each of the typed words in it.
  function found() {
    var typed = box.value.trim().toLowerCase(), words = typed.split(/\s+/), rows = all();
    var exact = rows.filter(function (row) { return typed && row.dataset.id.toLowerCase() === typed; });
    return exact.length ? exact : rows.filter(function (row) {
      return words.every(function (word) { return row.dataset.name.indexOf(word) > -1; });
    });
  }
  function shorten() {
    var left = found();
    all().forEach(function (row) {
      row.hidden = left.indexOf(row) < 0 || (!box.value.trim() && onlyMissing.checked && isHere(row));
    });
    document.querySelectorAll("#names [data-group]").forEach(function (group) { group.hidden = !group.querySelector("[data-name]:not([hidden])"); });
    return left;
  }
  function clear() { box.value = ""; shorten(); }

  box.addEventListener("input", function () {
    var left = shorten();
    if (!box.value.trim()) say(start);
    else if (!left.length) offerToAdd();
    else if (left.length > 1) say(left.length + " people match.");
    else if (isHere(left[0])) say(left[0].dataset.who + " is here already.");
    else say("Enter ticks " + left[0].dataset.who + ".");
  });
  box.addEventListener("keydown", function (e) {
    if (e.key !== "Enter") return;
    e.preventDefault();
    var left = box.value.trim() ? found() : [];
    if (left.length === 1 && !isHere(left[0])) left[0].querySelector(".tick").click();
    else if (left.length === 1) { say(left[0].dataset.who + " is here already."); clear(); }
  });
  onlyMissing.addEventListener("change", shorten);

  // By now the button that was pressed has made way for its new self, so the event comes from the page around it.
  document.body.addEventListener("htmx:afterRequest", function (e) {
    var pressed = e.detail.requestConfig.elt, row = pressed.closest("[data-name]"), group = pressed.closest("[data-group]");
    if (!(row || group) || !e.detail.successful) return;
    var isTick = !row || e.detail.requestConfig.parameters.here === "1";
    say((row ? row.dataset.who : "Everyone in " + group.dataset.group) + (isTick ? " is here." : " has no tick any more."));
    if (isTick && navigator.vibrate) navigator.vibrate(60);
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
    if (e.target === waits) { if (status < 500) notTaken(); }
    else if (e.target === refresher) return;
    else if (status >= 502 && status <= 504) lost(e);  // the website is being started again
    else say("That didn't work. Load the page again.", true);
  });

  // Without a connection a tick waits on this phone, on a shelf in localStorage: "ticks", who made it, and the address it goes
  // to. There it is {the id of a place: [1 or 0, when, the name]}. All of a shelf goes together once the connection is back, or
  // when that person opens this page or the page of another list again.
  var refresher = document.querySelector("[data-refresh]"), waits = document.querySelector("[data-waiting]");
  var shelf = "ticks " + waits.getAttribute("data-waiting"), mine = shelf.slice(0, shelf.lastIndexOf(" ") + 1);
  var onItsWay = null, stuck = {};  // stuck: the shelves that the website didn't take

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
    waits.hidden = !many;
    waits.textContent = stuck[shelf] ? "The website didn't take these ticks, so tell an organiser: " + namesOf(ticks) + "."
      : (many === 1 ? "1 tick waits" : many + " ticks wait") + " on this phone for the internet. Keep this page open, or open it again later.";
  }
  function lost(e) {
    var asked = e.detail.requestConfig, row = asked.elt.closest("[data-name]"), group = asked.elt.closest("[data-group]");
    if (!row && !group) return;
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
    var from = nextShelf(), ticks = from && read(from), now = Date.now();
    if (!from || onItsWay) return;
    onItsWay = { from: from, ticks: ticks };
    htmx.ajax("POST", from.slice(mine.length), { source: waits, swap: "none", values: { ticks: Object.keys(ticks).map(function (place) {
      return [place, ticks[place][0], Math.max(0, Math.round((now - ticks[place][1]) / 1000))].join(":");
    }).join(",") } }).then(sent, sent);
  }
  function sent() { onItsWay = null; }
  // The answer says who couldn't get a tick. A name that was tapped in the meantime stays for the next time.
  document.body.addEventListener("ticks-sent", function (e) {
    var left = read(onItsWay.from);
    Object.keys(onItsWay.ticks).forEach(function (place) {
      if (String(left[place]) === String(onItsWay.ticks[place])) delete left[place];
    });
    write(onItsWay.from, left);
    if (e.detail.refused.length) say(e.detail.refused.join(" "), true);
    else if (onItsWay.from === shelf) say("The internet is back, and every tick is saved.");
    htmx.trigger(refresher, "again");
  });
  function notTaken() {
    stuck[onItsWay.from] = true;
    if (onItsWay.from === shelf) showWaiting();
    else say("The website didn't take the ticks of another list, so tell an organiser: " + namesOf(onItsWay.ticks) + ".", true);
  }
  window.addEventListener("online", send);
  setInterval(send, 10000);
  showWaiting();
  send();
})();
