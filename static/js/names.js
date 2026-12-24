// The list of names on the day (attendance/who_came.html). It gets shorter while someone types a name or an ID, and Enter
// ticks the one who is left, so a row of ID numbers can be typed in one after the other. An ID or an email that nobody on the
// list has goes along to the page that adds someone.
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
  document.body.addEventListener("htmx:afterSettle", function (e) { if (e.target.id === "names") shorten(); });
  ["htmx:sendError", "htmx:responseError"].forEach(function (name) {
    document.body.addEventListener(name, function (e) {
      if (e.target.hasAttribute("data-refresh")) return;
      say(name === "htmx:sendError" ? "No connection. That tick is not saved: try again." : "That didn't work. Load the page again.", true);
    });
  });
})();
