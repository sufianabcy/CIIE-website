// KL-CIIE portal: small interactions shared by every page.
// No framework. Each block checks for its elements first, so pages only pay for what they use.
(function () {
  "use strict";
  var root = document.documentElement;
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var finePointer = window.matchMedia("(hover: hover) and (pointer: fine)").matches;

  function store(key, value) {
    try {
      if (value === undefined) return localStorage.getItem(key);
      localStorage.setItem(key, value);
    } catch (e) { return null; }
  }

  // Theme: follows the phone or laptop setting until someone picks one.
  document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var next = root.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
      root.setAttribute("data-bs-theme", next);
      store("theme", next);
    });
  });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function (e) {
    var saved = store("theme");
    if (saved !== "light" && saved !== "dark") root.setAttribute("data-bs-theme", e.matches ? "dark" : "light");
  });

  // Mobile menu: full height panel, links arrive one after another.
  var toggle = document.querySelector("[data-menu-toggle]");
  var menu = document.getElementById("mobile-menu");
  function setMenu(open) {
    document.body.classList.toggle("menu-open", open);
    if (toggle) {
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      toggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    }
    if (menu) menu.toggleAttribute("inert", !open);
  }
  if (toggle && menu) {
    setMenu(false);
    toggle.addEventListener("click", function () { setMenu(!document.body.classList.contains("menu-open")); });
    menu.addEventListener("click", function (e) { if (e.target.closest("a")) setMenu(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") setMenu(false); });
    window.matchMedia("(min-width: 992px)").addEventListener("change", function () { setMenu(false); });
  }

  // Toasts from Django messages leave by themselves after a few seconds.
  document.querySelectorAll(".toast-stack .alert").forEach(function (el, i) {
    if (el.classList.contains("alert-danger")) return;
    setTimeout(function () {
      el.classList.add("is-leaving");
      setTimeout(function () { el.remove(); }, 400);
    }, 6000 + i * 600);
  });

  // Without a connection the browser would show an error page in place of what was typed, so then a form stays here and says
  // so. Some browsers think that they are offline when they aren't: a small question to the website tells.
  function sayNoConnection() {
    var stack = document.querySelector(".toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      stack.setAttribute("role", "status");
      document.getElementById("main").before(stack);
    }
    stack.innerHTML = '<div class="alert alert-danger">No internet, so nothing was sent. What you typed is still here: try again in a moment.</div>';
  }

  // Buttons on normal forms show they are working, so nobody taps twice.
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (form.hasAttribute("hx-post") || e.defaultPrevented) return;
    if (navigator.onLine === false && !form.hasAttribute("data-is-online")) {
      e.preventDefault();
      fetch("/ops/healthz/", { cache: "no-store" }).then(function () {
        form.setAttribute("data-is-online", "");
        form.requestSubmit(e.submitter);
      }, sayNoConnection);
      return;
    }
    if (form.hasAttribute("data-no-busy")) return;
    var btn = e.submitter || form.querySelector("button[type=submit], button:not([type])");
    if (btn && btn.classList.contains("btn")) {
      setTimeout(function () { btn.classList.add("is-loading"); btn.setAttribute("aria-busy", "true"); }, 0);
    }
  });
  // The browser's Back button brings the page back as it was left: its buttons work again.
  window.addEventListener("pageshow", function (e) {
    if (e.persisted) document.querySelectorAll(".btn.is-loading").forEach(function (btn) {
      btn.classList.remove("is-loading");
      btn.removeAttribute("aria-busy");
    });
  });

  // A password can be shown while it is typed.
  document.querySelectorAll("[data-show-password]").forEach(function (btn) {
    var box = document.getElementById(btn.getAttribute("data-show-password"));
    btn.hidden = false;
    btn.addEventListener("click", function () {
      var show = box.type === "password";
      box.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
      btn.setAttribute("aria-label", show ? "Hide the password" : "Show the password");
      box.focus();
    });
  });

  // A button that copies what is in a box: data-copy="the id of the box".
  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    var box = document.getElementById(btn.getAttribute("data-copy"));
    if (!navigator.clipboard) return;
    btn.hidden = false;
    btn.addEventListener("click", function () {
      navigator.clipboard.writeText(box.value).then(function () {
        btn.textContent = "Copied";
        setTimeout(function () { btn.textContent = "Copy"; }, 2000);
      });
    });
  });

  // The end of an event: so many hours after its start, until someone picks another time.
  document.querySelectorAll("[data-hours-after]").forEach(function (end) {
    var start = document.getElementById(end.getAttribute("data-hours-after"));
    var filledIn = "";
    start.addEventListener("change", function () {
      var at = new Date(start.value);
      if (isNaN(at) || end.value !== filledIn) return;
      at.setMinutes(at.getMinutes() + 60 * end.getAttribute("data-hours") - at.getTimezoneOffset());
      end.value = filledIn = at.toISOString().slice(0, 16);
    });
  });

  // Lines that a form can have more of: a button adds one, up to data-most. On a mark sheet the marks add up while they are typed.
  document.querySelectorAll("[data-lines]").forEach(function (lines) {
    var form = lines.closest("form");
    var count = form.querySelector('[name="' + lines.getAttribute("data-lines") + '-TOTAL_FORMS"]');
    var empty = form.querySelector("[data-empty-line]");
    var add = form.querySelector("[data-add-line]");
    var total = form.querySelector("[data-lines-total]");
    function addUp() {
      if (!total) return;
      var sum = 0;
      lines.querySelectorAll("[data-line]").forEach(function (line) {
        var taken = line.querySelector('[name$="-DELETE"]');
        if (line.querySelector('[name$="-label"]').value.trim() && !(taken && taken.checked)) sum += parseFloat(line.querySelector("[data-line-marks]").value) || 0;
      });
      total.textContent = Math.round(sum * 100) / 100;
    }
    var most = parseInt(lines.getAttribute("data-most"), 10) || Infinity;
    add.hidden = count.value >= most;
    add.addEventListener("click", function () {
      lines.insertAdjacentHTML("beforeend", empty.innerHTML.replace(/__prefix__/g, count.value));
      count.value = parseInt(count.value, 10) + 1;
      add.hidden = count.value >= most;
      lines.lastElementChild.querySelector("input:not([type=hidden])").focus();
    });
    form.addEventListener("input", addUp);
    addUp();
  });

  // On a laptop, the first box of a short form is ready to type in. On a phone, the keys would cover half of the page.
  var shortForm = finePointer && document.querySelector("[data-short-form]");
  if (shortForm) {
    var boxes = Array.prototype.slice.call(shortForm.querySelectorAll("input:not([type=hidden]):not([type=radio]):not([type=checkbox]):not([hidden])"));
    var isEmpty = function (box) { return !box.value; };
    var first = shortForm.querySelector("[aria-invalid=true]") ||
      boxes.filter(function (box) { return box.required && isEmpty(box); })[0] || (boxes.every(isEmpty) && boxes[0]);
    if (first) first.focus({ preventScroll: true });
  }

  // Reveal sections once as they scroll into view.
  var revealEls = document.querySelectorAll("[data-reveal]");
  if ("IntersectionObserver" in window && revealEls.length) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) { entry.target.classList.add("is-in"); io.unobserve(entry.target); }
      });
    }, { rootMargin: "0px 0px -10% 0px", threshold: 0.12 });
    revealEls.forEach(function (el) { io.observe(el); });
  } else {
    revealEls.forEach(function (el) { el.classList.add("is-in"); });
    document.querySelectorAll(".seat-bar").forEach(function (el) { el.classList.add("is-in"); });
  }

  // Seat bars and counters animate when seen.
  var countEls = document.querySelectorAll("[data-count-to], .seat-bar");
  if ("IntersectionObserver" in window && countEls.length) {
    var cio = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        var el = entry.target;
        cio.unobserve(el);
        if (el.classList.contains("seat-bar")) { el.classList.add("is-in"); return; }
        var end = parseInt(el.getAttribute("data-count-to"), 10) || 0;
        if (reduce || end < 2) { el.textContent = end.toLocaleString("en-IN"); return; }
        var start = performance.now(), dur = 1400;
        (function tick(now) {
          var p = Math.min(1, (now - start) / dur);
          var eased = 1 - Math.pow(1 - p, 4);
          el.textContent = Math.round(end * eased).toLocaleString("en-IN");
          if (p < 1) requestAnimationFrame(tick);
        })(start);
      });
    }, { threshold: 0.4 });
    countEls.forEach(function (el) { cio.observe(el); });
  }

  // 3D tilt on event cards and the pass (mouse and trackpad only).
  function tilt(el, max) {
    var raf = 0, rx = 0, ry = 0;
    el.addEventListener("pointermove", function (e) {
      if (e.pointerType !== "mouse") return;
      var r = el.getBoundingClientRect();
      var px = (e.clientX - r.left) / r.width - 0.5;
      var py = (e.clientY - r.top) / r.height - 0.5;
      rx = (-py * max).toFixed(2); ry = (px * max).toFixed(2);
      el.classList.add("is-tilting");
      if (!raf) raf = requestAnimationFrame(function () {
        raf = 0;
        el.style.setProperty("--trx", rx + "deg");
        el.style.setProperty("--try", ry + "deg");
      });
    });
    el.addEventListener("pointerleave", function () {
      el.classList.remove("is-tilting");
      el.style.setProperty("--trx", "0deg");
      el.style.setProperty("--try", "0deg");
    });
  }
  if (finePointer && !reduce) {
    document.querySelectorAll("[data-tilt]").forEach(function (el) { tilt(el, parseFloat(el.getAttribute("data-tilt")) || 8); });
  }

  // Hero stage: follows the pointer, and turns a little as you scroll past it.
  var stage = document.querySelector("[data-stage]");
  if (stage && !reduce) {
    var rig = stage.querySelector(".stage-rig");
    var target = { x: -8, y: 14 }, cur = { x: -8, y: 14 }, scrollTurn = 0, running = false;
    function loop() {
      cur.x += (target.x - cur.x) * 0.08;
      cur.y += (target.y - cur.y) * 0.08;
      rig.style.setProperty("--rx", (cur.x + scrollTurn * 10).toFixed(2) + "deg");
      rig.style.setProperty("--ry", (cur.y - scrollTurn * 24).toFixed(2) + "deg");
      if (Math.abs(target.x - cur.x) > 0.05 || Math.abs(target.y - cur.y) > 0.05) { requestAnimationFrame(loop); } else { running = false; }
    }
    function kick() { if (!running) { running = true; requestAnimationFrame(loop); } }
    var hero = stage.closest(".hero") || stage;
    if (finePointer) {
      hero.addEventListener("pointermove", function (e) {
        var px = e.clientX / window.innerWidth - 0.5;
        var py = e.clientY / window.innerHeight - 0.5;
        target.y = 14 + px * 30;
        target.x = -8 - py * 20;
        kick();
      });
      hero.addEventListener("pointerleave", function () { target.x = -8; target.y = 14; kick(); });
    } else {
      // Touch screens: a slow sway so the scene still feels alive.
      var t0 = performance.now();
      (function sway(now) {
        var t = (now - t0) / 1000;
        target.y = 14 + Math.sin(t * 0.6) * 12;
        target.x = -8 + Math.cos(t * 0.45) * 6;
        kick();
        if (document.visibilityState === "visible") requestAnimationFrame(sway);
      })(t0);
    }
    var ticking = false;
    window.addEventListener("scroll", function () {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(function () {
        var r = hero.getBoundingClientRect();
        scrollTurn = Math.max(0, Math.min(1, -r.top / Math.max(1, r.height)));
        kick();
        ticking = false;
      });
    }, { passive: true });
    kick();
  }

  // Tagline: each word lights up as it crosses a line 65% down the screen.
  var tagline = document.querySelector("[data-tagline]");
  if (tagline) {
    var words = [];
    var accent = (tagline.getAttribute("data-accent") || "").split("|");
    var accentRed = (tagline.getAttribute("data-accent-red") || "").split("|");
    var text = tagline.textContent.trim().replace(/\s+/g, " ");
    tagline.textContent = "";
    text.split(" ").forEach(function (word, i, all) {
      var span = document.createElement("span");
      var clean = word.replace(/[^\w]/g, "");
      span.className = "w" + (accent.indexOf(clean) > -1 ? " accent" : "") + (accentRed.indexOf(clean) > -1 ? " accent-red" : "");
      span.textContent = word;
      tagline.appendChild(span);
      if (i < all.length - 1) tagline.appendChild(document.createTextNode(" "));
      words.push(span);
    });
    if (reduce) {
      words.forEach(function (w) { w.classList.add("on"); });
    } else {
      var pending = false;
      var update = function () {
        pending = false;
        var line = window.innerHeight * 0.65;
        words.forEach(function (w) { w.classList.toggle("on", w.getBoundingClientRect().top < line); });
      };
      window.addEventListener("scroll", function () { if (!pending) { pending = true; requestAnimationFrame(update); } }, { passive: true });
      window.addEventListener("resize", update);
      update();
    }
  }

  // How it works: three steps drive the phone. Auto plays until someone taps a step.
  var how = document.querySelector("[data-how]");
  if (how) {
    var steps = how.querySelectorAll("[data-step]");
    var screens = how.querySelectorAll("[data-screen]");
    var current = 0, timer = null, ms = 5000, auto = !reduce, visible = false;
    how.style.setProperty("--how-ms", ms + "ms");
    var typeTarget = how.querySelector("[data-type]");
    var typeTimer = null;
    function typeIt() {
      if (!typeTarget) return;
      clearInterval(typeTimer);
      var full = typeTarget.getAttribute("data-type"), n = 0;
      if (reduce) { typeTarget.textContent = full; return; }
      typeTarget.textContent = "";
      typeTimer = setInterval(function () {
        n += 1; typeTarget.textContent = full.slice(0, n);
        if (n >= full.length) clearInterval(typeTimer);
      }, 55);
    }
    function show(i) {
      current = i;
      steps.forEach(function (s, k) {
        s.classList.toggle("is-active", k === i);
        s.setAttribute("aria-selected", k === i ? "true" : "false");
        var bar = s.querySelector(".bar");
        if (bar) { bar.style.animation = "none"; void bar.offsetWidth; bar.style.animation = ""; }
      });
      screens.forEach(function (s, k) { s.classList.toggle("is-active", k === i); s.setAttribute("aria-hidden", k === i ? "false" : "true"); });
      if (i === 0) typeIt();
      clearTimeout(timer);
      if (auto && visible) timer = setTimeout(function () { show((current + 1) % steps.length); }, ms);
    }
    steps.forEach(function (s, i) {
      s.addEventListener("click", function () { auto = false; how.classList.add("is-paused"); show(i); });
    });
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          var was = visible;
          visible = entry.isIntersecting;
          if (visible && !was) show(current);
          if (!visible) clearTimeout(timer);
        });
      }, { threshold: 0.35 }).observe(how);
    } else { visible = true; show(0); }
    if (reduce) how.classList.add("is-paused");
  }

  // The week strip picks a free evening, again and again.
  var week = document.querySelector("[data-week]");
  if (week && !reduce) {
    var days = week.querySelectorAll(".day:not(.busy)");
    var k = 0;
    setInterval(function () {
      days.forEach(function (d) { d.classList.remove("pick"); });
      days[k % days.length].classList.add("pick");
      k += 1;
    }, 1600);
  }

  // Countdown on the next registered event.
  document.querySelectorAll("[data-countdown]").forEach(function (el) {
    var at = new Date(el.getAttribute("data-countdown")).getTime(), startsIn = el.previousElementSibling;
    function paint() {
      var s = Math.max(0, Math.floor((at - Date.now()) / 1000));
      var d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
      startsIn.hidden = s === 0;
      el.textContent = s === 0 ? "Happening now" : (d > 0 ? d + "d " : "") + h + "h " + (m < 10 ? "0" : "") + m + "m";
    }
    paint();
    setInterval(paint, 30000);
  });
})();

// Client side checks for forms marked data-validate: required fields and email format, shown inline.
(function () {
  "use strict";
  var emailRe = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  // Shows under one answer what is wrong with it, and says whether anything is.
  function isWrong(form, input) {
    if (input.type === "hidden" || input.disabled || !input.getClientRects().length) return false;  // nor one that another answer hides
    var msg = "";
    var radio = input.type === "radio";
    var value = radio ? form.querySelector('[name="' + input.name + '"]:checked') : (input.value || "").trim();
    if (input.required && !value) msg = radio ? "Please pick one." : "Please fill this in.";
    else if (input.type === "email" && value && !emailRe.test(value)) msg = "That email doesn't look right. Check for a missing @ or dot.";
    else if (input.minLength > 0 && input.value.length < input.minLength) msg = "Use at least " + input.minLength + " characters.";
    var slot = form.querySelector('[data-error-for="' + (radio ? "id_" + input.name : input.id) + '"]');
    input.classList.toggle("is-invalid", !!msg);
    input.setAttribute("aria-invalid", msg ? "true" : "false");
    if (slot) { slot.textContent = msg; slot.hidden = !msg; }
    return !!msg;
  }
  document.querySelectorAll("form[data-validate]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      var wrong = Array.prototype.filter.call(form.querySelectorAll("input, textarea, select"), function (input) { return isWrong(form, input); });
      if (!wrong.length) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      wrong[0].focus();
    }, true);
    // The message goes as soon as the answer is right.
    form.addEventListener("input", function (e) {
      if (e.target.getAttribute("aria-invalid") !== "true") return;
      form.querySelectorAll('[name="' + e.target.name + '"]').forEach(function (input) { isWrong(form, input); });
    });
  });
})();

// Phone sticky bar on the event page: hide it while the real ticket box is on screen.
(function () {
  "use strict";
  var bar = document.querySelector("[data-sticky-cta]");
  if (!bar || !("IntersectionObserver" in window)) return;
  var target = document.getElementById(bar.getAttribute("data-sticky-cta"));
  if (!target) return;
  new IntersectionObserver(function (entries) {
    bar.classList.toggle("is-hidden", entries[0].isIntersecting);
  }, { threshold: 0.2 }).observe(target);
})();

// Number boxes: the mouse wheel scrolls the page, it never changes the number in a focused box.
(function () {
  "use strict";
  document.addEventListener("wheel", function (e) {
    var el = document.activeElement;
    if (el && el.type === "number" && el === e.target) el.blur();
  }, { passive: true });
})();

// Every number box with a maximum (marks, self-score, ...): a value above it, or below its minimum, is brought back as
// it is typed, with a short note. The server checks again.
(function () {
  "use strict";
  document.addEventListener("input", function (e) {
    var input = e.target;
    if (!input || input.type !== "number" || input.value === "") return;
    var row = input.closest(".mark-field");
    var v = parseFloat(input.value);
    var max = parseFloat(input.getAttribute("max") || (row && row.getAttribute("data-max")));
    var min = parseFloat(input.getAttribute("min"));
    var holder = row ? row.firstElementChild : input.parentElement;
    var note = holder && holder.querySelector("[data-limit-note]");
    if (!note && holder) {
      note = document.createElement("div");
      note.className = "invalid-feedback d-block";
      note.setAttribute("data-limit-note", "");
      holder.appendChild(note);
    }
    if (note) note.textContent = "";
    if (!isNaN(max) && v > max) { input.value = max; if (note) note.textContent = "The most for this is " + max + "."; }
    else if (!isNaN(min) && v < min) { input.value = min; if (note) note.textContent = "The least for this is " + min + "."; }
  }, true);
})();

// Faculty marking: 1 to 5 stars per criterion. Each star carries the marks the server works out for it; picking one
// shows its marks beside the stars and adds up the total. The server works the marks out again on saving.
(function () {
  "use strict";
  var form = document.querySelector("form[data-marks]");
  if (!form) return;
  var out = form.querySelector("[data-marks-total]");
  var box = out && out.closest(".mark-total");
  function marksIn(row) {
    var picked = row.querySelector(".star-input:checked");
    var shown = row.querySelector("[data-star-marks]");
    if (picked) {
      if (shown) shown.textContent = picked.getAttribute("data-marks");
      return parseFloat(picked.getAttribute("data-marks"));
    }
    var typed = row.querySelector("[data-typed]");
    return typed ? parseFloat(typed.getAttribute("data-typed")) : NaN;
  }
  function sum() {
    var hundredths = 0;
    form.querySelectorAll(".mark-field").forEach(function (row) {
      var v = marksIn(row);
      if (!isNaN(v)) hundredths += Math.round(v * 100);
    });
    if (out) out.textContent = hundredths / 100;
    if (box) box.classList.remove("is-over");
  }
  form.addEventListener("change", sum);
  sum();
})();
