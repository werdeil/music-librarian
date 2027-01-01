// A filter applied as soon as it changes.
(function () {
    "use strict";

    document.addEventListener("change", function (event) {
        if (event.target.matches("[data-autosubmit]")) {
            event.target.form.submit();
        }
    });
}());

// A cover looked up while its page stays usable: how many sources have answered is asked twice a second, then
// the album's cards are replaced by those of the page the lookup answers with. Without script, the form is sent.
(function () {
    "use strict";

    function follow(form, box) {
        var step = box.querySelector("[data-step]");
        var bar = box.querySelector("progress");
        var waiting = box.querySelector("[data-waiting]");
        var timer = null;
        var over = false;

        function ask() {
            fetch(form.dataset.progress)
                .then(function (response) { return response.ok ? response.json() : {}; })
                .then(function (state) {
                    if (state.total && !over) {
                        step.textContent = state.title_only ? step.dataset.title : step.dataset.names;
                        bar.max = state.total;
                        bar.value = state.done;
                        waiting.textContent = state.waiting
                            ? waiting.dataset.waiting.replace("{names}", state.waiting) : "";
                    }
                })
                .catch(function () {})
                .then(function () {
                    if (!over) {
                        timer = window.setTimeout(ask, 500);
                    }
                });
        }

        step.textContent = step.dataset.names;
        waiting.textContent = "";
        bar.value = 0;
        box.hidden = false;
        ask();
        return function () {
            over = true;
            window.clearTimeout(timer);
            box.hidden = true;
        };
    }

    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (form.id !== "cover-look-up") {
            return;
        }
        event.preventDefault();
        var button = document.querySelector("button[form=cover-look-up]");
        if (button.disabled) {
            return;
        }
        var failed = form.querySelector("[data-failed]");
        var data = new FormData(form);
        var stop = follow(form, form.querySelector("[data-running]"));
        button.disabled = true;
        failed.hidden = true;
        fetch(form.action, { method: "POST", body: data })
            .then(function (response) { return response.ok ? response.text() : Promise.reject(); })
            .then(function (html) {
                var cards = new window.DOMParser().parseFromString(html, "text/html").querySelector(".cover-compare");
                stop();
                document.querySelector(".cover-compare").replaceWith(cards);
                var next = cards.querySelector("[autofocus]") || cards.querySelector("button[form=cover-look-up]");
                next.focus({ preventScroll: true });
            })
            .catch(function () {
                stop();
                button.disabled = false;
                failed.hidden = false;
            });
    });
}());

// The discs, composers and groupings of an album's tracks that have none, folded until asked for and
// folded again on a second click; without script, they stay so.
(function () {
    "use strict";

    document.querySelectorAll("[data-shows-columns]").forEach(function (button) {
        var table = document.getElementById(button.dataset.showsColumns);
        var folded = ["discs", "composers", "groupings"].filter(function (name) {
            return !table.classList.contains(name);
        });
        var cells = table.querySelectorAll("[data-full-row]");
        var width = cells.length ? cells[0].colSpan : 0;
        var labels = [button.textContent, button.dataset.fewer];
        button.hidden = false;
        button.addEventListener("click", function () {
            var open = button.getAttribute("aria-expanded") !== "true";
            folded.forEach(function (name) {
                table.classList.toggle(name, open);
            });
            cells.forEach(function (cell) {
                cell.colSpan = open ? table.tHead.rows[0].cells.length : width;
            });
            button.setAttribute("aria-expanded", String(open));
            button.textContent = labels[open ? 1 : 0];
        });
    });
}());

// On a phone, a track's card folds to its number and title; one holding a repeated value or to sort
// out starts open.
(function () {
    "use strict";

    document.querySelectorAll("[data-track-more]").forEach(function (button) {
        var row = button.closest("tr");
        function show(open) {
            row.classList.toggle("folded", !open);
            button.setAttribute("aria-expanded", open ? "true" : "false");
        }
        button.hidden = false;
        show(row.querySelector("input.repeated") !== null || row.classList.contains("to-sort"));
        button.addEventListener("click", function () {
            show(row.classList.contains("folded"));
        });
    });
}());

// The values of an album field whose tracks differ: one highlights its tracks while pointed at or
// chosen, and choosing it puts it in the field, all but the empty value.
(function () {
    "use strict";

    var buttons = document.querySelectorAll("[data-spread]");
    var chosen = null;

    function mark(button, on) {
        button.dataset.rows.split(" ").forEach(function (row) {
            var tr = document.querySelector("tr[data-row='" + row + "']");
            if (tr) {
                tr.classList.toggle("spread-hit", on);
            }
        });
    }

    function show(button) {
        document.querySelectorAll("tr.spread-hit").forEach(function (tr) {
            tr.classList.remove("spread-hit");
        });
        if (button) {
            mark(button, true);
        }
    }

    buttons.forEach(function (button) {
        button.addEventListener("mouseenter", function () { show(button); });
        button.addEventListener("focus", function () { show(button); });
        button.addEventListener("mouseleave", function () { show(chosen); });
        button.addEventListener("blur", function () { show(chosen); });
        button.addEventListener("click", function () {
            var field = button.form.elements.namedItem(button.dataset.spread);
            buttons.forEach(function (other) { other.removeAttribute("aria-pressed"); });
            chosen = chosen === button ? null : button;
            if (chosen) {
                button.setAttribute("aria-pressed", "true");
                if (button.dataset.value) {
                    field.value = button.dataset.value;
                }
            }
            show(chosen);
        });
    });
}());

(function () {
    "use strict";

    document.querySelectorAll("[data-shows-dialog]").forEach(function (opener) {
        opener.addEventListener("click", function () {
            opener.nextElementSibling.showModal();
        });
    });
}());

// A pass card opens its options in a dialog, each warning shown while its box makes the pass long, a
// group's title ticking all its boxes, or unticking them once all are; without script, the card submits
// the options as ticked by default.
(function () {
    "use strict";

    document.querySelectorAll("[data-opens-dialog]").forEach(function (opener) {
        var form = opener.form;
        var dialog = form.querySelector("dialog");
        if (!dialog) {
            return;
        }
        var warnings = dialog.querySelectorAll("[data-long]");

        function update() {
            warnings.forEach(function (warning) {
                var box = form.elements.namedItem(warning.dataset.long);
                warning.hidden = box.checked !== (warning.dataset.longWhen === "checked");
            });
        }

        opener.addEventListener("click", function (event) {
            event.preventDefault();
            if (!dialog.open) {
                update();
                dialog.showModal();
            }
        });
        dialog.addEventListener("change", update);
        dialog.querySelectorAll("[data-toggles-group]").forEach(function (title) {
            title.addEventListener("click", function () {
                var boxes = title.parentElement.querySelectorAll("input[type=checkbox]");
                var tick = Array.prototype.some.call(boxes, function (box) { return !box.checked; });
                boxes.forEach(function (box) { box.checked = tick; });
                update();
            });
        });
        dialog.addEventListener("close", function () { form.reset(); });
        dialog.querySelector("[data-closes-dialog]").addEventListener("click", function () {
            dialog.close();
        });
    });
}());

// Caught on the document: the calls to action live in a part of the page replaced as it refreshes.
(function () {
    "use strict";

    document.addEventListener("click", function (event) {
        var cta = event.target.closest("[data-runs-pass]");
        var command = cta && document.querySelector(
            ".launch-dialog input[name=command][value=\"" + cta.dataset.runsPass + "\"]");
        if (!command) {
            return;
        }
        event.preventDefault();
        var form = command.form;
        var launch = form.closest("dialog");
        if (!launch.open) {
            launch.showModal();
        }
        var opener = form.querySelector("[data-opens-dialog]");
        var options = form.querySelector("dialog");
        if (!opener || !options) {
            return;
        }
        opener.click();
        if (cta.dataset.ticksOnly !== undefined) {
            var ticked = cta.dataset.ticksOnly.split(" ");
            options.querySelectorAll("input[type=checkbox]").forEach(function (box) {
                box.checked = ticked.indexOf(box.name) !== -1;
            });
            options.dispatchEvent(new window.Event("change"));
        }
    });
}());

// The panel of the passes and an album's menu close on a click outside it or on Escape.
(function () {
    "use strict";

    function open() {
        return document.querySelector("#activity details[open], details[data-menu][open]");
    }

    document.addEventListener("click", function (event) {
        var details = open();
        if (details && !details.contains(event.target)) {
            details.open = false;
        }
    });
    document.addEventListener("keydown", function (event) {
        var details = open();
        if (details && event.key === "Escape") {
            details.open = false;
            details.querySelector("summary").focus();
        }
    });
}());

// The parts of a page kept up to date (the passes running, the Library section); an open panel stays open.
(function () {
    "use strict";

    var REFRESH_MS = 5000;

    function refresh(slot) {
        fetch(slot.dataset.refresh)
            .then(function (response) {
                if (!response.ok) {
                    throw new Error(response.statusText);
                }
                return response.text();
            })
            .then(function (html) {
                var open = slot.querySelector("details[open]") !== null;
                slot.innerHTML = html;
                var details = slot.querySelector("details");
                if (details && open) {
                    details.open = true;
                }
            })
            .catch(function () { return null; })
            .then(function () { setTimeout(refresh, REFRESH_MS, slot); });
    }

    document.querySelectorAll("[data-refresh]").forEach(function (slot) {
        setTimeout(refresh, REFRESH_MS, slot);
    });
}());

// A page showing lists still being built moves its progress bars, and reloads once they are built,
// unless something was typed, ticked or unfolded meanwhile.
(function () {
    "use strict";

    var POLL_MS = 2000;
    var marker = document.querySelector("[data-reload-when-built]");
    if (!marker) {
        return;
    }
    var url = marker.dataset.reloadWhenBuilt;
    var bars = document.querySelectorAll("[data-build-progress]");
    var percents = document.querySelectorAll("[data-build-percent]");
    var touched = false;

    function touch() {
        touched = true;
    }
    document.addEventListener("input", touch);
    document.addEventListener("toggle", touch, true);

    function poll() {
        if (touched) {
            return;
        }
        fetch(url)
            .then(function (response) { return response.json(); })
            .then(function (data) {
                bars.forEach(function (bar) {
                    bar.value = data.percent;
                    bar.textContent = data.percent + " %";
                });
                percents.forEach(function (percent) {
                    percent.textContent = data.percent + " %";
                });
                if (touched) {
                    return;
                }
                if (data.ready) {
                    window.showLoading();
                    window.location.reload();
                } else {
                    setTimeout(poll, POLL_MS);
                }
            })
            .catch(function () { setTimeout(poll, POLL_MS * 5); });
    }

    setTimeout(poll, POLL_MS);
}());

// The output of a running pass, appended as it is written, and its duration, until the pass ends.
(function () {
    "use strict";

    var POLL_INTERVAL_MS = 2000;
    var log = document.getElementById("log");
    if (!log || !log.dataset.live) {
        return;
    }
    var url = log.dataset.live;
    var offset = Number(log.dataset.from) || 0;
    var kind = log.dataset.kind || "";
    var duration = document.getElementById("run-duration");

    function atBottom() {
        return log.scrollHeight - log.scrollTop - log.clientHeight < 24;
    }

    function append(lines) {
        var follow = atBottom();
        lines.forEach(function (line) {
            var span = document.createElement("span");
            span.className = line.kind ? "line " + line.kind : "line";
            span.textContent = line.text;
            log.appendChild(span);
            log.appendChild(document.createTextNode("\n"));
        });
        if (follow) {
            log.scrollTop = log.scrollHeight;
        }
    }

    function poll() {
        fetch(url + "?from=" + offset + "&kind=" + encodeURIComponent(kind))
            .then(function (response) { return response.json(); })
            .then(function (data) {
                append(data.lines);
                offset = data.next;
                if (duration && data.duration) {
                    duration.textContent = data.duration;
                }
                if (data.lines.length) {
                    kind = data.lines[data.lines.length - 1].kind;
                }
                if (data.status === "running") {
                    setTimeout(poll, POLL_INTERVAL_MS);
                } else {
                    window.showLoading();
                    window.location.reload();
                }
            })
            .catch(function () {
                setTimeout(poll, POLL_INTERVAL_MS * 5);
            });
    }

    log.scrollTop = log.scrollHeight;
    setTimeout(poll, POLL_INTERVAL_MS);
}());

// The instrumental box puts the mark in its track's lyrics and locks them; unticked, the text it
// replaced comes back.
(function () {
    "use strict";

    document.querySelectorAll("[data-instrumental]").forEach(function (box) {
        var text = box.form.elements.namedItem(box.dataset.target);
        var mark = box.dataset.instrumental;
        var kept = "";

        function update() {
            if (box.checked && text.value !== mark) {
                kept = text.value;
                text.value = mark;
            } else if (!box.checked && text.value === mark) {
                text.value = kept;
            }
            text.readOnly = box.checked;
        }

        box.addEventListener("change", update);
        update();
    });
}());

// Whether a form's field no longer holds what the page was served with.
(function () {
    "use strict";

    window.fieldChanged = function (el) {
        if (el.type === "file") {
            return el.files.length > 0;
        }
        if (el.type === "checkbox" || el.type === "radio") {
            return el.checked !== el.defaultChecked;
        }
        if (el.tagName === "SELECT") {
            return Array.prototype.some.call(el.options, function (o) { return o.selected !== o.defaultSelected; });
        }
        return el.type !== "hidden" && "defaultValue" in el && el.value !== el.defaultValue;
    };
}());

// Leaving an album's page with changes neither applied nor discarded asks first: a field changed, an image
// picked, or a preview shown. The browser words the question; sending the form or discarding asks nothing.
(function () {
    "use strict";

    var form = document.getElementById("album-form");
    if (!form) {
        return;
    }
    var leaving = false;

    form.addEventListener("submit", function () { leaving = true; });
    document.querySelectorAll("[data-discards]").forEach(function (link) {
        link.addEventListener("click", function () { leaving = true; });
    });
    window.addEventListener("beforeunload", function (event) {
        if (!leaving && (form.hasAttribute("data-unsaved")
                || Array.prototype.some.call(form.elements, window.fieldChanged))) {
            event.preventDefault();
            event.returnValue = "";
        }
    });
}());

// A track's lyrics open under it from their cell; those changed in the form stay open.
(function () {
    "use strict";

    document.querySelectorAll("[data-lyrics-toggle]").forEach(function (button) {
        var row = document.getElementById(button.dataset.lyricsToggle);
        if (!row) {
            return;
        }
        function show(open) {
            row.hidden = !open;
            button.setAttribute("aria-expanded", open ? "true" : "false");
        }
        show(row.hasAttribute("data-open"));
        button.addEventListener("click", function () {
            show(row.hidden);
            if (!row.hidden) {
                row.querySelector("textarea").focus();
            }
        });
    });
}());

// A track's own album fields: closed, its fieldset is disabled and the form sends none of them.
(function () {
    "use strict";

    document.querySelectorAll("[data-track-album]").forEach(function (button) {
        var row = document.getElementById(button.dataset.trackAlbum);
        if (!row) {
            return;
        }
        var fieldset = row.querySelector("fieldset");
        function show(open) {
            row.hidden = !open;
            fieldset.disabled = !open;
            button.setAttribute("aria-expanded", open ? "true" : "false");
        }
        button.hidden = false;
        show(row.hasAttribute("data-open"));
        button.addEventListener("click", function () {
            show(row.hidden);
            if (!row.hidden) {
                row.querySelector("input").focus();
            }
        });
    });
}());

// Look up online puts what the providers have for the track, as typed in the form, in its lyrics box,
// to preview with the rest of the form; the instrumental box follows. An answer turned down for its
// title, artist or length can be taken all the same.
(function () {
    "use strict";

    document.querySelectorAll("[data-lookup]").forEach(function (button) {
        var form = button.form;
        var text = form.elements.namedItem(button.dataset.target);
        var status = button.parentElement.querySelector("[data-lookup-status]");
        var box = button.parentElement.querySelector("[data-instrumental]");
        var anyway = button.parentElement.querySelector("[data-lookup-anyway]");
        var turnedDown = null;

        function fill(found) {
            var instrumental = found === box.dataset.instrumental;
            if (box.checked !== instrumental) {
                box.checked = instrumental;
                box.dispatchEvent(new window.Event("change"));
            }
            if (!instrumental) {
                text.value = found;
            }
        }

        anyway.addEventListener("click", function () {
            fill(turnedDown.text);
            status.textContent = turnedDown.message;
            anyway.hidden = true;
        });

        button.addEventListener("click", function () {
            var data = new FormData();
            data.append("csrf", form.elements.namedItem("csrf").value);
            data.append("folder", form.elements.namedItem("folder").value);
            data.append("file", button.dataset.file);
            data.append("artist", form.elements.namedItem(button.dataset.track + ".artist").value);
            data.append("title", form.elements.namedItem(button.dataset.track + ".title").value);
            data.append("album", form.elements.namedItem("album.album").value);
            data.append("compilation", form.elements.namedItem("album.compilation").value);
            button.disabled = true;
            anyway.hidden = true;
            status.textContent = button.dataset.running;
            fetch(button.dataset.lookup, { method: "POST", body: data })
                .then(function (response) { return response.json(); })
                .then(function (found) {
                    status.textContent = found.message;
                    turnedDown = found.anyway;
                    if (turnedDown) {
                        anyway.textContent = turnedDown.label;
                        anyway.hidden = false;
                    }
                    if (found.text !== null) {
                        fill(found.text);
                    }
                })
                .catch(function () { status.textContent = ""; })
                .then(function () { button.disabled = false; });
        });
    });
}());

// The awaited box marks its track at once, apart from the form, and its row says so, as does Later
// once no track is left to sort out; a mark refused leaves the box as it was.
(function () {
    "use strict";

    document.querySelectorAll("[data-awaited]").forEach(function (box) {
        var form = box.form;
        var shown = document.querySelector("[data-lyrics-toggle='" + box.closest("tr").id + "']");
        var row = shown.closest("tr");
        var later = document.querySelector("[data-later][data-list='lyrics']");

        box.addEventListener("change", function () {
            var data = new FormData();
            data.append("csrf", form.elements.namedItem("csrf").value);
            data.append("folder", form.elements.namedItem("folder").value);
            data.append("file", box.dataset.file);
            data.append("awaited", box.checked ? "1" : "0");
            box.disabled = true;
            fetch(box.dataset.awaited, { method: "POST", body: data })
                .then(function (response) {
                    if (!response.ok) {
                        throw new Error(response.statusText);
                    }
                    box.defaultChecked = box.checked;
                    row.classList.toggle("to-sort", !box.checked);
                    shown.textContent = box.checked ? box.dataset.shownAwaited : box.dataset.shownToSort;
                    if (later) {
                        var sortedOut = !document.querySelector("tr.to-sort");
                        later.querySelector("[data-label]").textContent = sortedOut ? later.dataset.sortedOut
                            : later.dataset.later;
                        later.querySelector(".icon-after").classList.toggle("hidden", !sortedOut);
                    }
                })
                .catch(function () {
                    box.checked = box.defaultChecked;
                    window.alert(box.dataset.failed);
                })
                .then(function () { box.disabled = false; });
        });
    });
}());

// A guest box keeps its title as it is at once, apart from the form; the row, the field and Later follow what
// is left to fix. A mark refused leaves the box as it was.
(function () {
    "use strict";

    var form = document.getElementById("album-form");
    var boxes = Array.prototype.slice.call(document.querySelectorAll("[data-feat-kept]"));
    var later = document.querySelector("[data-later][data-list='feat']");

    function update() {
        var n = boxes.filter(function (box) { return !box.checked; }).length;
        if (later) {
            later.querySelector("[data-label]").textContent = n ? later.dataset.later : later.dataset.sortedOut;
            later.querySelector(".icon-after").classList.toggle("hidden", Boolean(n));
        }
    }

    boxes.forEach(function (box) {
        box.addEventListener("change", function () {
            var data = new FormData();
            data.append("csrf", form.elements.namedItem("csrf").value);
            data.append("folder", form.elements.namedItem("folder").value);
            data.append("file", box.dataset.file);
            data.append("kept", box.checked ? "1" : "0");
            box.disabled = true;
            fetch(box.dataset.featKept, { method: "POST", body: data })
                .then(function (response) {
                    if (!response.ok) {
                        throw new Error(response.statusText);
                    }
                    box.defaultChecked = box.checked;
                    form.elements.namedItem(box.dataset.title).classList.toggle("guest-named", !box.checked);
                    var move = box.closest("td").querySelector("[data-feat-move]");
                    if (move && !move.dataset.moved) {
                        move.hidden = box.checked;
                    }
                    box.closest("tr").classList.toggle("to-fix", !box.checked);
                    update();
                })
                .catch(function () {
                    box.checked = box.defaultChecked;
                    window.alert(box.dataset.failed);
                })
                .then(function () { box.disabled = false; });
        });
    });
}());

// A guest's button moves the title's guests into the artist field, those it lacks added after its names,
// and takes the feat. out of the title unless it was edited, then goes; the album's preview applies them.
(function () {
    "use strict";

    var form = document.getElementById("album-form");

    Array.prototype.forEach.call(document.querySelectorAll("[data-feat-move]"), function (button) {
        button.addEventListener("click", function () {
            var title = form.elements.namedItem(button.dataset.title);
            var artist = form.elements.namedItem(button.dataset.artist);
            var names = artist.value.split(";").map(function (name) { return name.trim(); })
                .filter(Boolean);
            var held = names.map(function (name) { return name.toLowerCase(); });
            JSON.parse(button.dataset.guests).forEach(function (guest) {
                if (held.indexOf(guest.toLowerCase()) < 0) {
                    names.push(guest);
                    held.push(guest.toLowerCase());
                }
            });
            artist.value = names.join("; ");
            if (title.value === title.defaultValue) {
                title.value = button.dataset.titleValue;
            }
            [title, artist].forEach(function (field) {
                field.dispatchEvent(new window.Event("input", { bubbles: true }));
            });
            button.dataset.moved = "1";
            button.hidden = true;
        });
    });
}());

// A page following a pass asks every few seconds whether it ended, then goes to the page the server
// names (the album where the pass left it), else reloads.
(function () {
    "use strict";

    var POLL_MS = 2000;
    var panel = document.querySelector("[data-follow]");
    if (!panel) {
        return;
    }

    function shown(progress) {
        var duration = panel.querySelector("[data-follow-duration]");
        var details = panel.querySelector("[data-follow-details]");
        var step = panel.querySelector("[data-follow-step]");
        if (!progress || !duration) {
            return;
        }
        duration.textContent = progress.duration || "";
        details.href = progress.url;
        details.hidden = false;
        step.textContent = progress.step;
        step.hidden = !progress.step;
    }

    function poll() {
        fetch(panel.dataset.follow)
            .then(function (response) { return response.json(); })
            .then(function (data) {
                if (!data.done) {
                    shown(data.progress);
                    setTimeout(poll, POLL_MS);
                } else if (data.album) {
                    window.showLoading();
                    window.location.replace(data.album);
                } else {
                    window.showLoading();
                    window.location.reload();
                }
            })
            .catch(function () { setTimeout(poll, POLL_MS * 5); });
    }

    setTimeout(poll, POLL_MS);
}());

// The library's search runs as it is typed or changed: the results are swapped in place, asked again
// while the album list is being built, and the address follows, each condition of the advanced search
// in its short form (c=composer:empty); a field offers the operators of its kind, an operator the
// values it takes. Without script, the button searches and the form's rows are read side by side.
(function () {
    "use strict";

    var TYPING_MS = 250;
    var BUILDING_MS = 2000;
    var form = document.querySelector("[data-live-search]");
    var results = document.getElementById("results");
    if (!form || !results) {
        return;
    }
    var kinds = JSON.parse(form.dataset.kinds);
    var bare = JSON.parse(form.dataset.bare);
    var operators = JSON.parse(form.dataset.operators);
    var names = JSON.parse(form.dataset.operatorNames);
    var list = form.querySelector("[data-conditions]");
    var add = form.querySelector("[data-add-condition]");
    var timer = null;
    var wanted = null;

    function part(row, selector) {
        return row.querySelector(selector);
    }

    function shape(row) {
        var op = part(row, "[data-operator]").value;
        part(row, "[data-tag]").hidden = part(row, "[data-field]").value !== "tag";
        part(row, "[data-value]").hidden = bare.indexOf(op) !== -1;
        part(row, "[data-upto]").hidden = op !== "between";
    }

    function offer(row) {
        var select = part(row, "[data-operator]");
        var kept = select.value;
        var ops = operators[kinds[part(row, "[data-field]").value]];
        select.innerHTML = "";
        ops.forEach(function (op) {
            select.add(new window.Option(names[op], op, false, op === kept));
        });
        shape(row);
    }

    function condition(row) {
        var field = part(row, "[data-field]").value;
        var op = part(row, "[data-operator]").value;
        var value = part(row, "[data-value]").value.trim();
        var upto = row.querySelector("[name=w]").value.trim();
        if (field === "tag") {
            var tag = part(row, "[data-tag]").value.trim().toLowerCase();
            if (!tag) {
                return null;
            }
            field = "tag." + tag;
        }
        if (bare.indexOf(op) !== -1) {
            return field + ":" + op;
        }
        if (!value || (op === "between" && !upto)) {
            return null;
        }
        return field + ":" + op + ":" + value + (op === "between" ? ":" + upto : "");
    }

    function address() {
        var params = new URLSearchParams();
        var q = form.elements.namedItem("q").value.trim();
        var sort = form.elements.namedItem("sort").value;
        var view = form.elements.namedItem("view");
        var conditions = [];
        if (q) {
            params.append("q", q);
        }
        if (sort !== "artist") {
            params.append("sort", sort);
        }
        if (view && view.value !== "albums") {
            params.append("view", view.value);
        }
        list.querySelectorAll("[data-condition]").forEach(function (row) {
            var c = condition(row);
            if (c && conditions.indexOf(c) === -1) {
                conditions.push(c);
                params.append("c", c);
            }
        });
        if (conditions.length && form.elements.namedItem("match").value === "any") {
            params.append("match", "any");
        }
        var query = params.toString().replace(/%3A/gi, ":");
        return form.action + (query ? "?" + query : "");
    }

    function search() {
        var url = address();
        if (url === wanted) {
            return;
        }
        wanted = url;
        fetch(url)
            .then(function (response) { return response.text(); })
            .then(function (html) {
                var fresh = new DOMParser().parseFromString(html, "text/html").getElementById("results");
                if (fresh && url === wanted) {
                    results.innerHTML = fresh.innerHTML;
                    window.history.replaceState(null, "", url);
                    if (fresh.querySelector("[data-reload-when-built]")) {
                        setTimeout(function () { wanted = null; search(); }, BUILDING_MS);
                    }
                }
            })
            .catch(function () { wanted = null; });
    }

    function soon() {
        clearTimeout(timer);
        timer = setTimeout(search, TYPING_MS);
    }

    function now() {
        clearTimeout(timer);
        search();
    }

    function blank(row) {
        var fresh = row.cloneNode(true);
        fresh.querySelectorAll("input").forEach(function (input) { input.value = ""; });
        part(fresh, "[data-field]").value = "any";
        offer(fresh);
        part(fresh, "[data-operator]").value = "contains";
        shape(fresh);
        part(fresh, "[data-drop]").hidden = false;
        return fresh;
    }

    list.querySelectorAll("[data-condition]").forEach(function (row) {
        part(row, "[data-drop]").hidden = false;
    });
    add.hidden = false;
    add.addEventListener("click", function () {
        var rows = list.querySelectorAll("[data-condition]");
        var row = blank(rows[rows.length - 1]);
        list.appendChild(row);
        part(row, "[data-field]").focus();
    });
    list.addEventListener("click", function (event) {
        var drop = event.target.closest("[data-drop]");
        if (!drop) {
            return;
        }
        event.preventDefault();
        var row = drop.closest("[data-condition]");
        if (list.querySelectorAll("[data-condition]").length > 1) {
            row.remove();
        } else {
            list.replaceChild(blank(row), row);
        }
        now();
    });
    form.addEventListener("input", function (event) {
        if (event.target.tagName === "INPUT" && event.target.type !== "radio") {
            soon();
        }
    });
    form.elements.namedItem("q").addEventListener("input", function () {
        if (!form.contains(this)) {
            soon();
        }
    });
    form.addEventListener("change", function (event) {
        var row = event.target.closest("[data-condition]");
        if (row && event.target.matches("[data-field]")) {
            offer(row);
        } else if (row && event.target.matches("[data-operator]")) {
            shape(row);
        }
        if (event.target.tagName === "SELECT" || event.target.type === "radio") {
            now();
        }
    });
    form.addEventListener("submit", function (event) {
        event.preventDefault();
        now();
    });
}());

// On a phone, the library's search box takes the place of its stand-in in the header, rendered
// at the same size so that the swap moves nothing.
(function () {
    "use strict";

    var pill = document.querySelector("[data-header-search]");
    var slot = document.querySelector("[data-search-slot]");
    if (!pill || !slot) {
        return;
    }
    var spot = document.createComment("search");
    var phone = window.matchMedia("(max-width: 640px)");
    pill.before(spot);

    function place() {
        pill.classList.toggle("top-search", phone.matches);
        if (phone.matches && slot.isConnected) {
            slot.replaceWith(pill);
        } else if (!phone.matches && !slot.isConnected) {
            pill.replaceWith(slot);
            spot.after(pill);
        }
    }

    place();
    phone.addEventListener("change", place);
}());

// A split question's answers: a separator clicked joins the names on each side of it, and the
// typed names show as they will be written.
(function () {
    "use strict";

    function chip(name) {
        var span = document.createElement("span");
        span.className = "part";
        span.textContent = name;
        return span;
    }

    function counted(form, n) {
        var count = form.querySelector("[data-count]");
        count.textContent = count.dataset.count.replace("{n}", n);
    }

    document.querySelectorAll("[data-joints]").forEach(function (form) {
        var parts = form.querySelector(".parts");
        var submit = form.querySelector("button[type=submit]");
        function names() {
            var found = [];
            parts.childNodes.forEach(function (node) {
                if (node.classList.contains("part")) {
                    if (node.previousSibling && node.previousSibling.getAttribute("aria-pressed") === "true") {
                        found[found.length - 1] += node.previousSibling.dataset.joint + node.textContent;
                    } else {
                        found.push(node.textContent);
                    }
                }
            });
            return found;
        }
        form.querySelectorAll("[data-joint]").forEach(function (joint) {
            joint.disabled = false;
            joint.addEventListener("click", function () {
                var pressed = joint.getAttribute("aria-pressed") !== "true";
                joint.setAttribute("aria-pressed", String(pressed));
                var found = names();
                form.elements.names.value = found.join("; ");
                submit.value = form.querySelector("[data-joint][aria-pressed=true]") ? "names" : "split";
                counted(form, found.length);
            });
        });
        if (form.querySelector("[data-joint]")) {
            form.querySelector("[data-hint]").hidden = false;
        }
    });

    document.querySelectorAll("[data-typed-names]").forEach(function (form) {
        var typed = form.elements.names;
        var preview = form.querySelector("[data-preview]");
        var note = form.querySelector("[data-known-note]");
        var asked = 0;
        var waiting;

        function mark(found, known) {
            preview.querySelectorAll(".part").forEach(function (part, i) {
                part.classList.toggle("known", known.indexOf(found[i]) !== -1);
            });
            note.hidden = !known.length;
        }

        function look(found) {
            var turn = ++asked;
            var query = new URLSearchParams();
            found.forEach(function (name) {
                query.append("name", name);
            });
            fetch(form.dataset.known + "?" + query.toString())
                .then(function (response) {
                    return response.ok ? response.json() : { known: [] };
                })
                .then(function (answer) {
                    if (turn === asked) {
                        mark(found, answer.known);
                    }
                })
                .catch(function () {
                    return undefined;
                });
        }

        function show() {
            var found = typed.value.split(";").map(function (name) {
                return name.trim();
            }).filter(Boolean);
            preview.replaceChildren.apply(preview, found.map(chip));
            preview.hidden = !found.length;
            note.hidden = true;
            window.clearTimeout(waiting);
            asked += 1;
            if (found.length) {
                waiting = window.setTimeout(look, 200, found);
            }
        }
        typed.addEventListener("input", show);
        show();
    });
}());

// A dedupe question's answer: each other spelling shows the one it will be written as.
(function () {
    "use strict";

    document.querySelectorAll("[data-unify]").forEach(function (form) {
        function show() {
            var checked = form.querySelector("input[name=target]:checked");
            var target = form.elements.other.value.trim() || (checked ? checked.value : "");
            form.querySelectorAll("[data-name]").forEach(function (row) {
                row.hidden = !target || row.dataset.name === target;
                row.querySelector("[data-target]").textContent = target;
            });
        }
        form.addEventListener("input", show);
        form.addEventListener("change", show);
    });
}());

// A genre question's answers: what the genre becomes follows the genre picked.
(function () {
    "use strict";

    document.querySelectorAll("[data-becomes]").forEach(function (form) {
        var source = form.querySelector("[data-source]");
        var target = form.querySelector("[data-target]");
        function show() {
            target.textContent = source.value.trim() || "…";
        }
        source.addEventListener("input", show);
        source.addEventListener("change", show);
    });
}());

// A dedupe question's own spelling: typing it picks it, picking a listed one empties it.
(function () {
    "use strict";

    var other = document.querySelector("[data-other-choice]");
    if (!other) {
        return;
    }
    var typed = other.form.elements.other;
    typed.addEventListener("input", function () {
        other.checked = true;
        typed.required = true;
    });
    other.form.querySelectorAll("input[name=target]").forEach(function (radio) {
        radio.addEventListener("change", function () {
            typed.required = other.checked;
            if (other.checked) {
                typed.focus();
            } else {
                typed.value = "";
            }
        });
    });
}());

// Look the edition up lists what the providers know of the album, as typed in the form; taking a year,
// a genre or a release type puts it in the album's field, to preview with the rest of the form.
(function () {
    "use strict";

    document.querySelectorAll("[data-editions]").forEach(function (button) {
        var form = button.form;
        var out = document.getElementById(button.dataset.target);
        var status = button.parentElement.querySelector("[data-editions-status]");

        button.addEventListener("click", function () {
            var data = new FormData();
            data.append("csrf", form.elements.namedItem("csrf").value);
            data.append("folder", form.elements.namedItem("folder").value);
            data.append("albumartist", form.elements.namedItem("album.albumartist").value);
            data.append("album", form.elements.namedItem("album.album").value);
            data.append("compilation", form.elements.namedItem("album.compilation").value);
            button.disabled = true;
            status.textContent = button.dataset.running;
            fetch(button.dataset.editions, { method: "POST", body: data })
                .then(function (response) { return response.ok ? response.text() : Promise.reject(); })
                .then(function (html) {
                    out.innerHTML = html;
                    [["year", "pickYear"], ["genre", "pickGenre"], ["releasetype", "pickReleasetype"]].forEach(function (pair) {
                        out.querySelectorAll("[data-pick-" + pair[0] + "]").forEach(function (pick) {
                            pick.addEventListener("click", function () {
                                var field = form.elements.namedItem("album." + pair[0]);
                                field.value = pick.dataset[pair[1]];
                                field.dispatchEvent(new window.Event("input", { bubbles: true }));
                                field.focus();
                            });
                        });
                    });
                })
                .catch(function () { out.textContent = ""; })
                .then(function () {
                    status.textContent = "";
                    button.disabled = false;
                });
        });
    });
}());

// Closing the panel of a pass that ended drops it at once; the address loses the request alike.
(function () {
    "use strict";

    document.querySelectorAll(".panel-close").forEach(function (link) {
        link.addEventListener("click", function (event) {
            event.preventDefault();
            link.closest(".panel").remove();
            window.history.replaceState(window.history.state, "", link.href);
        });
    });
}());

// Files sent to the Inbox: those the import takes, picked or dropped, folders kept whole, sent one at a
// time into a batch the dashboard moves into the Inbox once every file has arrived.
(function () {
    "use strict";

    var box = document.querySelector("[data-upload]");
    if (!box) {
        return;
    }
    var dialog = box.querySelector("dialog");
    var texts = JSON.parse(box.dataset.texts);
    var base = box.dataset.upload;
    var csrf = box.dataset.csrf;
    var extensions = box.dataset.extensions.split(" ");
    var junk = box.dataset.junk.split("/");
    var maxFile = Number(box.dataset.maxFile);
    var zone = dialog.querySelector("[data-drop-zone]");
    var inputs = { files: dialog.querySelector("[data-pick-files]"), folder: dialog.querySelector("[data-pick-folder]") };
    var list = dialog.querySelector("[data-upload-items]");
    var summary = dialog.querySelector("[data-upload-summary]");
    var progress = dialog.querySelector("[data-upload-progress]");
    var status = dialog.querySelector("[data-upload-status]");
    var send = dialog.querySelector("[data-upload-send]");
    var cancel = dialog.querySelector("[data-upload-cancel]");
    var close = dialog.querySelector("[data-upload-close]");
    var MB = 1024 * 1024;
    var chosen = [];
    var skipped = [];
    var sending = false;
    var stopping = false;
    var finished = false;
    var xhr = null;

    function format(text, values) {
        return text.replace(/\{(\w+)\}/g, function (all, key) { return key in values ? values[key] : all; });
    }

    function number(n) {
        return n.toLocaleString(document.documentElement.lang);
    }

    function fileName(path) {
        return path.slice(path.lastIndexOf("/") + 1);
    }

    function hidden(path) {
        return junk.indexOf(fileName(path)) >= 0 ||
            path.split("/").some(function (part) { return part.charAt(0) === "."; });
    }

    function taken(path) {
        var name = fileName(path);
        var dot = name.lastIndexOf(".");
        return path.split("/").every(Boolean) && dot > 0 && extensions.indexOf(name.slice(dot).toLowerCase()) >= 0;
    }

    function add(file, path) {
        if (hidden(path)) {
            return;
        }
        if (!taken(path)) {
            if (skipped.indexOf(path) < 0) {
                skipped.push(path);
            }
        } else if (!chosen.some(function (c) { return c.path === path; })) {
            chosen.push({ file: file, path: path });
        }
    }

    function total() {
        return chosen.reduce(function (sum, c) { return sum + c.file.size; }, 0);
    }

    function show() {
        var groups = [];
        var counts = {};
        chosen.forEach(function (c) {
            var top = c.path.split("/")[0];
            if (!(top in counts)) {
                groups.push({ name: top, folder: c.path !== top });
                counts[top] = 0;
            }
            counts[top] += 1;
        });
        list.textContent = "";
        groups.forEach(function (group) {
            var li = document.createElement("li");
            var n = counts[group.name];
            li.textContent = !group.folder ? group.name
                : format(n === 1 ? texts.folder_one : texts.folder_many, { name: group.name, n: number(n) });
            list.appendChild(li);
        });
        var parts = [];
        if (chosen.length) {
            parts.push(format(texts.selected, { n: number(chosen.length), size: number(Math.max(1, Math.round(total() / MB))) }));
        }
        if (skipped.length) {
            var named = skipped.length > 3 ? 2 : skipped.length;
            parts.push(format(skipped.length > named ? texts.skipped_more : texts.skipped,
                { names: skipped.slice(0, named).map(fileName).join(", "), n: number(skipped.length - named) }));
        }
        summary.textContent = parts.join(" · ");
        send.disabled = !chosen.length || sending || finished;
    }

    function walk(entry, path) {
        return new Promise(function (resolve) {
            if (entry.isFile) {
                entry.file(function (file) { add(file, path); resolve(); }, function () { resolve(); });
                return;
            }
            if (!entry.isDirectory) {
                resolve();
                return;
            }
            var reader = entry.createReader();
            var entries = [];
            (function more() {
                reader.readEntries(function (some) {
                    if (some.length) {
                        entries = entries.concat(some);
                        more();
                    } else {
                        Promise.all(entries.map(function (e) { return walk(e, path + "/" + e.name); })).then(resolve);
                    }
                }, function () { resolve(); });
            }());
        });
    }

    function reset() {
        chosen = [];
        skipped = [];
        stopping = false;
        finished = false;
        progress.hidden = true;
        progress.value = 0;
        status.textContent = "";
        send.hidden = cancel.hidden = false;
        close.hidden = true;
        show();
    }

    function form(values) {
        var data = new FormData();
        data.append("csrf", csrf);
        Object.keys(values).forEach(function (key) { data.append(key, values[key]); });
        return data;
    }

    function reason(code, text) {
        var fallback = code === 403 ? texts.expired : format(texts.http_error, { code: code });
        try {
            return JSON.parse(text).error || fallback;
        } catch (e) {
            return fallback;
        }
    }

    function post(url, values) {
        return fetch(url, { method: "POST", body: form(values) })
            .catch(function () { return Promise.reject(texts.unanswered); })
            .then(function (response) {
                return response.text().then(function (text) {
                    if (!response.ok) {
                        return Promise.reject(reason(response.status, text));
                    }
                    return text ? JSON.parse(text) : null;
                });
            });
    }

    function sendFile(batch, c, before, size, index) {
        return new Promise(function (resolve, reject) {
            if (stopping) {
                reject(null);
                return;
            }
            xhr = new XMLHttpRequest();
            xhr.open("POST", base + "/" + batch + "?path=" + encodeURIComponent(c.path));
            xhr.setRequestHeader("X-CSRF-Token", csrf);
            xhr.setRequestHeader("Content-Type", "application/octet-stream");
            xhr.upload.addEventListener("progress", function (event) {
                progress.value = size ? (before + event.loaded) / size : 1;
            });
            xhr.addEventListener("load", function () {
                if (xhr.status === 204) {
                    resolve();
                } else {
                    reject(reason(xhr.status, xhr.responseText));
                }
            });
            xhr.addEventListener("error", function () { reject(texts.unanswered); });
            xhr.addEventListener("abort", function () { reject(null); });
            status.textContent = format(texts.sending, { done: number(index + 1), total: number(chosen.length), name: c.path });
            xhr.send(c.file);
        });
    }

    function start() {
        var big = chosen.filter(function (c) { return c.file.size > maxFile; })[0];
        if (big) {
            status.textContent = format(texts.too_large, { name: big.path, gb: number(maxFile / 1024 / MB) });
            return;
        }
        var size = total();
        var batch = null;
        sending = true;
        stopping = false;
        progress.hidden = false;
        progress.value = 0;
        show();
        post(base, { size: size })
            .then(function (answer) {
                batch = answer.id;
                var before = 0;
                return chosen.reduce(function (previous, c, index) {
                    return previous.then(function () {
                        var done = sendFile(batch, c, before, size, index);
                        before += c.file.size;
                        return done;
                    });
                }, Promise.resolve());
            })
            .then(function () { return post(base + "/" + batch + "/done", {}); })
            .then(function (answer) {
                finished = true;
                progress.value = 1;
                status.textContent = answer.message;
                send.hidden = cancel.hidden = true;
                close.hidden = false;
                close.focus();
            })
            .catch(function (why) {
                if (batch) {
                    post(base + "/" + batch + "/cancel", {}).catch(function () { return null; });
                }
                progress.hidden = true;
                status.textContent = why === null ? texts.cancelled : format(texts.failed, { reason: why });
            })
            .then(function () {
                sending = false;
                xhr = null;
                show();
            });
    }

    function stop() {
        stopping = true;
        if (xhr) {
            xhr.abort();
        }
    }

    box.querySelector("[data-upload-open]").addEventListener("click", function () {
        reset();
        dialog.showModal();
    });
    dialog.querySelectorAll("[data-picks]").forEach(function (button) {
        button.addEventListener("click", function () {
            if (!sending && !finished) {
                inputs[button.dataset.picks].click();
            }
        });
    });
    Object.keys(inputs).forEach(function (kind) {
        inputs[kind].addEventListener("change", function () {
            Array.prototype.forEach.call(inputs[kind].files, function (file) {
                add(file, file.webkitRelativePath || file.name);
            });
            inputs[kind].value = "";
            show();
        });
    });
    dialog.addEventListener("dragover", function (event) {
        event.preventDefault();
        zone.classList.add("over");
    });
    dialog.addEventListener("dragleave", function (event) {
        if (!dialog.contains(event.relatedTarget)) {
            zone.classList.remove("over");
        }
    });
    dialog.addEventListener("drop", function (event) {
        event.preventDefault();
        zone.classList.remove("over");
        if (sending || finished) {
            return;
        }
        var entries = Array.prototype.map.call(event.dataTransfer.items, function (item) {
            return item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
        });
        if (entries.length && entries.every(Boolean)) {
            Promise.all(entries.map(function (entry) { return walk(entry, entry.name); })).then(show);
        } else {
            Array.prototype.forEach.call(event.dataTransfer.files, function (file) { add(file, file.name); });
            show();
        }
    });
    send.addEventListener("click", start);
    cancel.addEventListener("click", function () {
        if (sending) {
            stop();
        } else {
            dialog.close();
        }
    });
    dialog.addEventListener("cancel", function (event) {
        if (sending) {
            event.preventDefault();
            stop();
        }
    });
    close.addEventListener("click", function () { dialog.close(); });
    dialog.addEventListener("close", function () {
        if (finished) {
            window.showLoading();
            window.location.reload();
        }
    });
    window.addEventListener("beforeunload", function (event) {
        if (sending) {
            event.preventDefault();
            event.returnValue = "";
        }
    });
}());

// While the next page is on its way, which can take long during a pass, the page shows it is loading:
// a link followed, a form sent, a reload. A page left in a prompt to stay, or come back to, is itself again.
(function () {
    "use strict";

    var status = document.querySelector("[data-loading]");

    function leaving(control) {
        document.documentElement.classList.add("leaving");
        if (control) {
            control.classList.add("loading-from");
        }
        if (status) {
            status.textContent = status.dataset.loading;
        }
    }

    function stayed() {
        document.documentElement.classList.remove("leaving");
        document.querySelectorAll(".loading-from").forEach(function (control) {
            control.classList.remove("loading-from");
        });
        if (status) {
            status.textContent = "";
        }
    }

    window.showLoading = leaving;
    document.addEventListener("submit", function (event) {
        if (!event.defaultPrevented && !event.target.getAttribute("target")) {
            leaving(event.submitter);
        }
    });
    document.addEventListener("click", function (event) {
        var link = event.target.closest ? event.target.closest("a[href]") : null;
        if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey
                || event.shiftKey || event.altKey || link.getAttribute("target") || link.hasAttribute("download")
                || link.getAttribute("href").charAt(0) === "#"
                || new URL(link.href, window.location.href).origin !== window.location.origin) {
            return;
        }
        leaving(link);
    });
    // registered after the other scripts' own, so that a prompt to stay is known
    window.addEventListener("beforeunload", function (event) {
        if (event.defaultPrevented) {
            stayed();
        } else {
            leaving();
        }
    });
    window.addEventListener("pageshow", stayed);
}());

// iOS gives an app on its home screen no way to reload: pulling the page down from its top does. As iOS
// ignores beforeunload, changes not sent are asked about here.
(function () {
    "use strict";

    var PULL_PX = 110;
    var mark = document.querySelector("[data-pull-refresh]");
    if (!mark || !window.navigator.standalone) {
        return;
    }
    var start = null;
    var pulled = 0;

    function scrolledInside(el) {
        for (; el && el !== document.body; el = el.parentElement) {
            if (el.scrollTop > 0) {
                return true;
            }
        }
        return false;
    }

    function show(distance) {
        pulled = distance;
        mark.hidden = distance <= 0;
        mark.style.setProperty("--pulled", Math.min(distance / PULL_PX, 1));
        mark.classList.toggle("ready", distance >= PULL_PX);
    }

    function unsaved() {
        return document.querySelector("[data-unsaved]") !== null
            || Array.prototype.some.call(document.querySelectorAll("main form[method=post]"), function (form) {
                return !form.closest("dialog") && Array.prototype.some.call(form.elements, window.fieldChanged);
            });
    }

    function reset() {
        start = null;
        show(0);
    }

    document.addEventListener("touchstart", function (event) {
        reset();
        if (event.touches.length === 1 && window.scrollY <= 0
                && !event.target.closest("dialog, input, textarea, select") && !scrolledInside(event.target)) {
            start = {x: event.touches[0].clientX, y: event.touches[0].clientY};
        }
    }, {passive: true});
    document.addEventListener("touchmove", function (event) {
        if (!start) {
            return;
        }
        var down = event.touches[0].clientY - start.y;
        var across = Math.abs(event.touches[0].clientX - start.x);
        if (event.touches.length > 1 || (pulled <= 0 && across > Math.abs(down))) {
            reset();
        } else {
            show(down);
        }
    }, {passive: true});
    document.addEventListener("touchend", function () {
        var asked = start && pulled >= PULL_PX;
        start = null;
        if (asked && (!unsaved() || window.confirm(mark.dataset.pullRefresh))) {
            mark.classList.add("refreshing");
            window.showLoading();
            window.location.reload();
        } else {
            show(0);
        }
    });
    document.addEventListener("touchcancel", reset);
}());

// On a wide screen, an album's cover as tall as the lines beside it, 120 px at least; on a phone, as the style
// sheet sets it.
(function () {
    "use strict";

    var head = document.querySelector("[data-cover-fits]");
    if (!head || !window.ResizeObserver) {
        return;
    }
    var img = head.querySelector("img");
    var text = head.querySelector(":scope > div");
    var phone = window.matchMedia("(max-width: 640px)");
    var SMALLEST = 120;

    function fit() {
        var side = phone.matches ? "" : Math.max(SMALLEST, Math.round(text.getBoundingClientRect().height)) + "px";
        img.style.width = side;
        img.style.height = side;
    }

    new window.ResizeObserver(fit).observe(text);
    phone.addEventListener("change", fit);
}());

// A button that waits for its box to be ticked; without script, the box is required all the same.
(function () {
    "use strict";

    document.querySelectorAll("[data-unlocks]").forEach(function (box) {
        var button = document.getElementById(box.dataset.unlocks);
        function follow() {
            button.disabled = !box.checked;
        }
        box.addEventListener("change", follow);
        window.addEventListener("pageshow", follow);
        follow();
    });
}());
