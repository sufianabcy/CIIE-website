// Everyone who has a place (registrations/people.html). The list gets shorter while someone types a name, a team or an ID, and
// the bar at the bottom says how many are ticked.
(function () {
  "use strict";
  var list = document.querySelector("[data-people]");
  if (!list) return;
  var box = document.querySelector("[data-find]"), says = document.querySelector("[data-find-says]");
  var tickAll = list.querySelector("[data-tick-all]"), ticked = list.querySelector("[data-ticked]");
  var rows = Array.prototype.slice.call(list.querySelectorAll("[data-name]"));

  function boxesIn(some) { return some.map(function (row) { return row.querySelector('[name="ids"]'); }).filter(Boolean); }
  function isTicked(box) { return box.checked; }
  function shown() { return rows.filter(function (row) { return !row.hidden; }); }

  function count() {
    if (ticked) ticked.textContent = boxesIn(rows).filter(isTicked).length + " ticked";
    if (!tickAll) return;
    var below = boxesIn(shown()), n = below.filter(isTicked).length;
    tickAll.checked = n > 0 && n === below.length;
    tickAll.indeterminate = n > 0 && n < below.length;
  }
  function shorten() {
    var words = box.value.trim().toLowerCase().split(/\s+/);
    rows.forEach(function (row) {
      row.hidden = !words.every(function (word) { return row.dataset.name.indexOf(word) > -1; });
    });
    var n = shown().length;
    says.textContent = !box.value.trim() ? "" : !n ? "Nobody on this list matches." : n === 1 ? "1 person matches." : n + " people match.";
    count();
  }

  document.querySelector("[data-find-box]").hidden = rows.length < 2;
  if (tickAll) tickAll.parentElement.hidden = false;
  box.addEventListener("input", shorten);
  list.addEventListener("change", function (e) {
    if (e.target === tickAll) boxesIn(shown()).forEach(function (box) { box.checked = tickAll.checked; });
    count();
  });
  window.addEventListener("pageshow", shorten);  // the Back button brings back what was typed and ticked
})();
