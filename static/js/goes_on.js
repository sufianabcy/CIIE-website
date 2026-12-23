// Which teams go on to the next round (hackathon/who_goes_on.html). A number ticks the best teams, and a tick changes the
// number. Two teams with the same marks, of which only one goes on, are named.
(function () {
  "use strict";
  var form = document.querySelector("[data-goes-on]");
  if (!form) return;
  var number = form.querySelector("[data-how-many]"), same = form.querySelector("[data-same]"), count = form.querySelector("[data-ticked]");
  var boxes = Array.prototype.slice.call(form.querySelectorAll('[name="advance"]'));
  number.hidden = false;
  count.hidden = true;

  function ticked() { return boxes.filter(function (box) { return box.checked; }); }
  function compare() {
    var inside = ticked();
    count.textContent = inside.length;
    var pair = [];
    inside.forEach(function (box) {
      boxes.forEach(function (other) {
        if (!pair.length && !other.checked && box.dataset.marks && other.dataset.marks === box.dataset.marks) pair = [box.dataset.name, other.dataset.name];
      });
    });
    same.textContent = pair.length ? pair[0] + " and " + pair[1] + " have the same marks, but only " + pair[0] + " goes on." : "";
  }

  number.addEventListener("input", function () {
    var n = parseInt(number.value, 10) || 0;
    boxes.forEach(function (box, i) { box.checked = i < n; });
    compare();
  });
  form.addEventListener("change", function (e) {
    if (e.target.name !== "advance") return;
    number.value = ticked().length;
    compare();
  });
  form.addEventListener("submit", function (e) {
    var n = ticked().length;
    if (n && !window.confirm(n + " of " + boxes.length + " teams go on to " + form.dataset.next + ". Every team sees this right away.")) e.preventDefault();
  });
  compare();
})();
