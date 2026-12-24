// A list that gets shorter while someone types what they look for: people (registrations/people.html), teams, problems. What can be
// found is in data-name of each row, and the words for how many match are on the list. Where rows can be ticked, the bar at the
// bottom says how many are.
(function () {
  "use strict";
  var list = document.querySelector("[data-list]");
  if (!list) return;
  var box = document.querySelector("[data-find]"), says = document.querySelector("[data-find-says]"), words = list.dataset;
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
    var typed = box.value.trim().toLowerCase().split(/\s+/);
    rows.forEach(function (row) {
      row.hidden = !typed.every(function (word) { return row.dataset.name.indexOf(word) > -1; });
    });
    var n = shown().length;
    says.textContent = !box.value.trim() ? "" : !n ? words.none : n === 1 ? words.one : n + " " + words.many;
    count();
  }

  document.querySelector("[data-find-box]").hidden = rows.length < 2;
  if (tickAll) tickAll.parentElement.hidden = false;
  box.addEventListener("input", shorten);
  box.addEventListener("keydown", function (e) { if (e.key === "Enter") e.preventDefault(); });  // it never sends a form that it stands in
  list.addEventListener("change", function (e) {
    if (e.target === tickAll) boxesIn(shown()).forEach(function (box) { box.checked = tickAll.checked; });
    count();
  });
  window.addEventListener("pageshow", shorten);  // the Back button brings back what was typed and ticked
})();
