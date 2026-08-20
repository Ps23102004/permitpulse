// Fetches /api/rollups and renders a table of permit activity by area, for
// whichever city is selected. Deliberately minimal -- this exists to prove
// the pipeline works end to end, not as the final UI.
(function () {
  "use strict";

  var stateEl = document.getElementById("rollups-state");
  var resultEl = document.getElementById("rollups-result");
  var heroTitle = document.getElementById("hero-title");
  var cityButtons = document.querySelectorAll(".city-btn");

  var currentCity = "chicago";
  var currentResources = [];

  function panel(kind, title, body) {
    stateEl.innerHTML = "";
    resultEl.innerHTML = "";
    var section = document.createElement("div");
    section.className = "glass state-panel" + (kind === "error" ? " error" : "");
    var h2 = document.createElement("h2");
    h2.textContent = title;
    var p = document.createElement("p");
    p.textContent = body;
    section.appendChild(h2);
    section.appendChild(p);
    stateEl.appendChild(section);
  }

  function money(n) {
    return "$" + Math.round(n).toLocaleString("en-US");
  }

  function renderTable(payload) {
    stateEl.innerHTML = "";
    var note = document.createElement("p");
    note.className = "hero-copy";
    note.textContent = payload.scope.note || "";
    resultEl.appendChild(note);

    var hasCost = payload.scope.has_cost_field !== false && payload.cost_summary != null;
    var costByArea = {};
    (payload.cost_by_area || []).forEach(function (row) {
      costByArea[row.community_area_code] = row.total_reported_cost;
    });

    function cell(text, numeric) {
      var td = document.createElement("td");
      if (numeric) td.className = "num";
      td.textContent = text;
      return td;
    }

    var table = document.createElement("table");
    table.className = "rollup-table";
    var thead = document.createElement("thead");
    var headRow = document.createElement("tr");
    var headers = hasCost
      ? ["Area", "Permits", "Total reported cost", "Top permit type"]
      : ["Area", "Permits", "Top permit type"];
    headers.forEach(function (label, i) {
      var th = document.createElement("th");
      if (i === 1 || (hasCost && i === 2)) th.className = "num";
      th.textContent = label;
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    var tbody = document.createElement("tbody");
    payload.by_area.forEach(function (row) {
      var tr = document.createElement("tr");
      tr.appendChild(cell(row.community_area_name, false));
      tr.appendChild(cell(String(row.permit_count), true));
      if (hasCost) {
        var cost = costByArea[row.community_area_code] || 0;
        tr.appendChild(cell(money(cost), true));
      }
      tr.appendChild(cell(row.top_permit_type, false));
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    resultEl.appendChild(table);

    if (!hasCost) {
      var costNote = document.createElement("p");
      costNote.className = "hero-copy";
      costNote.textContent = "Cost data is not available in this city's dataset.";
      resultEl.appendChild(costNote);
    }
  }

  function setActiveCityButton(cityId) {
    cityButtons.forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.dataset.city === cityId ? "true" : "false");
    });
  }

  function loadCity(cityId) {
    currentCity = cityId;
    setActiveCityButton(cityId);
    panel("loading", "Loading rollups…", "Fetching /api/rollups?city=" + cityId + ".");

    fetch("/api/rollups?city=" + encodeURIComponent(cityId))
      .then(function (resp) {
        return resp.json().then(function (body) {
          return { ok: resp.ok, body: body };
        });
      })
      .then(function (result) {
        if (!result.ok) {
          panel(
            "error",
            "Couldn't load rollups",
            result.body.error || "The server returned an error."
          );
          return;
        }
        var scope = result.body.scope || {};
        currentResources = scope.official_resources || [];
        if (heroTitle && scope.city_display_name) {
          heroTitle.textContent = scope.city_display_name + " building permits, by area.";
        }
        if (scope.has_dataset === false) {
          panel(
            "info",
            "No permit data for this city",
            scope.note || "No permit dataset is available for this city."
          );
          return;
        }
        renderTable(result.body);
      })
      .catch(function (err) {
        panel("error", "Couldn't reach the server", String(err));
      });
  }

  cityButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (btn.dataset.city !== currentCity) loadCity(btn.dataset.city);
    });
  });

  loadCity(currentCity);

  // -- permit advisor -------------------------------------------------------

  var advisorForm = document.getElementById("advisor-form");
  var advisorQuestion = document.getElementById("advisor-question");
  var advisorSubmit = document.getElementById("advisor-submit");
  var advisorResult = document.getElementById("advisor-result");

  function renderOfficialResources() {
    var section = document.createElement("div");
    section.className = "advisor-resources";
    var label = document.createElement("p");
    label.className = "hero-copy";
    label.textContent = "Official resources:";
    section.appendChild(label);

    var list = document.createElement("ul");
    // Fixed, real links straight from the server's city config -- never
    // parsed out of the AI's free-text answer (that would be an injection
    // risk if the model ever hallucinates a URL despite instructions not to).
    currentResources.forEach(function (pair) {
      var li = document.createElement("li");
      var a = document.createElement("a");
      a.href = pair[1];
      a.textContent = pair[0];
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      li.appendChild(a);
      list.appendChild(li);
    });
    section.appendChild(list);
    return section;
  }

  function renderAdvisorAnswer(body) {
    advisorResult.innerHTML = "";
    var answer = document.createElement("p");
    answer.className = "advisor-answer";
    answer.textContent = body.answer;
    advisorResult.appendChild(answer);
    advisorResult.appendChild(renderOfficialResources());

    var matches = body.matched_permits || [];
    if (matches.length) {
      var label = document.createElement("p");
      label.className = "hero-copy";
      label.textContent = "Real permits this answer was grounded in:";
      advisorResult.appendChild(label);

      var list = document.createElement("ul");
      list.className = "advisor-matches";
      matches.forEach(function (m) {
        var cost = m.reported_cost != null ? money(m.reported_cost) : "cost not reported";
        var li = document.createElement("li");
        li.textContent =
          m.community_area_name + " -- " + m.permit_type + " (" + m.permit_status + "), " + cost;
        list.appendChild(li);
      });
      advisorResult.appendChild(list);
    }
  }

  function renderAdvisorError(message) {
    advisorResult.innerHTML = "";
    var section = document.createElement("div");
    section.className = "state-panel error";
    var p = document.createElement("p");
    p.textContent = message;
    section.appendChild(p);
    advisorResult.appendChild(section);
  }

  if (advisorForm) {
    advisorForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var question = advisorQuestion.value.trim();
      if (!question) return;

      advisorSubmit.disabled = true;
      advisorResult.innerHTML = "";
      var loading = document.createElement("p");
      loading.className = "hero-copy";
      loading.textContent = "Asking the local model…";
      advisorResult.appendChild(loading);

      fetch("/api/ask?city=" + encodeURIComponent(currentCity), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question }),
      })
        .then(function (resp) {
          return resp.json().then(function (body) {
            return { ok: resp.ok, body: body };
          });
        })
        .then(function (result) {
          advisorSubmit.disabled = false;
          if (!result.ok) {
            renderAdvisorError(result.body.error || "The server returned an error.");
            return;
          }
          renderAdvisorAnswer(result.body);
        })
        .catch(function (err) {
          advisorSubmit.disabled = false;
          renderAdvisorError("Couldn't reach the server: " + String(err));
        });
    });
  }
})();
