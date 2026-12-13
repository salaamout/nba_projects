/* ── Lists ─────────────────────────────────────────────────────── */
const LISTS = [
  { id: "regular-table",  key: "regular",  score: "regular_kyle"  },
  { id: "playoffs-table", key: "playoffs", score: "playoffs_kyle" },
  { id: "combined-table", key: "combined", score: "total_kyle", breakdown: true },
];

/* ── Boot ──────────────────────────────────────────────────────── */
document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("limit-select").addEventListener("change", loadData);
  loadData();
});

/* ── Fetch ─────────────────────────────────────────────────────── */
async function loadData() {
  const spinner = document.getElementById("spinner");
  const msg     = document.getElementById("update-msg");
  const limit   = document.getElementById("limit-select").value;
  spinner.classList.remove("hidden");
  msg.textContent = "Loading…";
  msg.className   = "update-msg";

  try {
    const res = await fetch(`/api/greatest_seasons?limit=${limit}`);
    if (!res.ok) throw new Error(res.statusText);
    const data = await res.json();
    for (const list of LISTS) renderList(list, data[list.key]);
    msg.textContent = "";
  } catch (err) {
    msg.textContent = `✗ ${err.message}`;
    msg.className   = "update-msg error";
  } finally {
    spinner.classList.add("hidden");
  }
}

/* ── Rendering ─────────────────────────────────────────────────── */
function renderList(list, rows) {
  const table = document.getElementById(list.id);
  table.innerHTML = "";

  if (!rows.length) {
    addRow(table, "td", ["No data yet."]);
    return;
  }

  const headers = ["#", "Player", "Year", "K.Y.L.E."];
  if (list.breakdown) headers.push("Reg", "PO");
  addRow(table, "th", headers);

  rows.forEach((row, i) => {
    const link = document.createElement("a");
    link.className   = "player-link";
    link.href        = `/player/${row.player_id}`;
    link.textContent = row.name;

    const cells = [
      i + 1,
      link,
      `${row.season_year}${row.in_progress ? "*" : ""}`,
      fmt(row[list.score]),
    ];
    if (list.breakdown) cells.push(fmt(row.regular_kyle), fmt(row.playoffs_kyle));
    addRow(table, "td", cells);
  });
}

function addRow(table, tag, cells) {
  const tr = table.insertRow();
  for (const content of cells) {
    const cell = document.createElement(tag);
    cell.append(content);
    tr.appendChild(cell);
  }
}

/* ── Formatting ─────────────────────────────────────────────────── */
function fmt(val) {
  if (val === null || val === undefined) return "—";
  return parseFloat(val).toFixed(2);
}
