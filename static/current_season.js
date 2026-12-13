/* ── State ─────────────────────────────────────────────────────── */
let tableData = [];
let sortCol = "adj_ppp_diff";
let sortDir = "desc";

/* ── Column definitions ────────────────────────────────────────── */
const COLUMNS = [
  { key: "rank",         label: "#",          format: row => row.rank,                  ascFirst: true },
  { key: "team",         label: "Team",       format: row => row.team,                  isName: true   },
  { key: "games",        label: "GP",         format: row => row.games                                 },
  { key: "wins",         label: "W-L",        format: row => `${row.wins}-${row.losses}`               },
  { key: "home",         label: "H/A",        format: row => `${row.home}/${row.away}`                 },
  { key: "ppp",          label: "Pts/100",    format: row => per100(row.ppp).toFixed(1)                },
  { key: "opp_ppp",      label: "Opp Pts/100", format: row => per100(row.opp_ppp).toFixed(1), ascFirst: true },
  { key: "ppp_diff",     label: "Diff",       format: row => signed(row.ppp_diff)                      },
  { key: "three_luck",   label: "3P Luck",    format: row => signed(row.three_luck)                    },
  { key: "ft_luck",      label: "FT Luck",    format: row => signed(row.ft_luck)                       },
  { key: "schedule_adj", label: "Schedule",   format: row => signed(row.schedule_adj)                  },
  { key: "venue_adj",    label: "Venue",      format: row => signed(row.venue_adj)                     },
  { key: "total_adj",    label: "Total Adj",  format: row => signed(row.total_adj)                     },
  { key: "adj_ppp_diff", label: "Adj Diff",   format: row => signed(row.adj_ppp_diff),  isTotal: true  },
];

/* ── Boot ──────────────────────────────────────────────────────── */
document.addEventListener("DOMContentLoaded", async () => {
  buildTableHeaders();
  document.getElementById("update-btn").addEventListener("click", refreshData);
  const stats = await loadData();
  if (stats && stats.stale) await refreshData();
});

/* ── Fetch ─────────────────────────────────────────────────────── */
async function loadData() {
  try {
    const stats = await apiFetch("/api/current_season_stats");
    showStats(stats);
    return stats;
  } catch (err) {
    showMessage(`✗ ${err.message}`, "error");
    return null;
  }
}

async function refreshData() {
  const btn     = document.getElementById("update-btn");
  const spinner = document.getElementById("spinner");
  btn.disabled = true;
  spinner.classList.remove("hidden");
  showMessage("Checking for new games…", "");

  try {
    const result = await apiFetch("/api/current_season_stats/refresh", { method: "POST" });
    showStats(result.stats);
    showMessage(`${result.games_added} new game${result.games_added === 1 ? "" : "s"}`, "success");
  } catch (err) {
    showMessage(`✗ ${err.message}`, "error");
  } finally {
    btn.disabled = false;
    spinner.classList.add("hidden");
  }
}

function showMessage(text, kind) {
  const msg = document.getElementById("update-msg");
  msg.textContent = text;
  msg.className   = `update-msg ${kind}`.trim();
}

function showStats(stats) {
  tableData = stats.teams;
  document.getElementById("season-heading").textContent = stats.season;
  document.getElementById("season-summary").textContent = stats.through
    ? `${stats.game_count} games, through ${stats.through}.`
    : "";
  document.getElementById("home-edge").textContent = stats.game_count
    ? ` (${signed(stats.home_edge)} per home game, ${signed(-stats.home_edge)} per away game)`
    : "";
  document.getElementById("league-three").textContent = stats.game_count
    ? ` (league ${percent(stats.league_three_pct)})`
    : "";
  document.getElementById("league-ft").textContent = stats.game_count
    ? ` (league ${percent(stats.league_ft_pct)})`
    : "";
  renderTable();
}

/* ── Table headers ─────────────────────────────────────────────── */
function buildTableHeaders() {
  const headerRow = document.getElementById("header-row");
  headerRow.innerHTML = "";

  for (const col of COLUMNS) {
    const th = document.createElement("th");
    th.textContent = col.label;
    th.dataset.key = col.key;
    if (!col.isName) {
      th.addEventListener("click", () => handleSort(col));
    }
    if (col.key === sortCol) th.classList.add(sortDir === "asc" ? "sort-asc" : "sort-desc");
    headerRow.appendChild(th);
  }
}

function handleSort(col) {
  if (sortCol === col.key) {
    sortDir = sortDir === "asc" ? "desc" : "asc";
  } else {
    sortCol = col.key;
    sortDir = col.ascFirst ? "asc" : "desc";
  }
  document.querySelectorAll("#header-row th").forEach(th => {
    th.classList.remove("sort-asc", "sort-desc");
    if (th.dataset.key === sortCol) {
      th.classList.add(sortDir === "asc" ? "sort-asc" : "sort-desc");
    }
  });
  renderTable();
}

/* ── Table rendering ───────────────────────────────────────────── */
function renderTable() {
  const tbody    = document.getElementById("table-body");
  const emptyMsg = document.getElementById("empty-msg");
  tbody.innerHTML = "";

  if (!tableData.length) {
    emptyMsg.classList.remove("hidden");
    return;
  }
  emptyMsg.classList.add("hidden");

  const sorted = [...tableData].sort((a, b) => {
    const delta = a[sortCol] - b[sortCol];
    return sortDir === "asc" ? delta : -delta;
  });

  for (const row of sorted) {
    tbody.appendChild(buildRow(row));
  }
}

function buildRow(row) {
  const tr = document.createElement("tr");

  for (const col of COLUMNS) {
    const td = document.createElement("td");
    if (col.isName) {
      td.className = "name-cell";
      td.textContent = col.format(row);
    } else {
      td.className = col.isTotal ? "kyle-cell cumulative-total" : "kyle-cell";
      const div = document.createElement("div");
      div.className   = "norm-val";
      div.textContent = col.format(row);
      td.appendChild(div);
    }
    tr.appendChild(td);
  }
  return tr;
}

/* ── API helper ────────────────────────────────────────────────── */
async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(err.error || res.statusText);
  }
  return res.json();
}

/* ── Formatting ─────────────────────────────────────────────────── */
/* The API reports per-possession values; the page shows them per 100. */
function per100(val) {
  return val * 100;
}

function percent(val) {
  return `${(val * 100).toFixed(1)}%`;
}

function signed(val) {
  return `${val >= 0 ? "+" : "−"}${Math.abs(per100(val)).toFixed(1)}`;
}
