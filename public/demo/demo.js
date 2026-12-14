"use strict";
const statusLine = document.querySelector("#status");
const rows = document.querySelector("#rows");
const body = rows.querySelector("tbody");
const download = document.querySelector("#download");
let lastReport = null;
let busy = false;

function render(report) {
  lastReport = report;
  statusLine.dataset.status = report.status;
  if (report.status === "changed") {
    statusLine.textContent = report.changes.length + " changed, added or removed cell(s) across " + report.compared_cells + " compared position(s).";
  } else if (report.status === "unchanged") {
    statusLine.textContent = "No differences found across " + report.compared_cells + " compared position(s).";
  } else {
    statusLine.textContent = "Review needed: " + report.reason;
  }
  body.replaceChildren();
  for (const change of report.changes) {
    const row = body.insertRow();
    row.insertCell().textContent = change.row;
    row.insertCell().textContent = change.heading;
    for (const side of ["before", "after"]) {
      const cell = row.insertCell();
      const value = change[side];
      if (!value) {
        cell.textContent = "—";
        continue;
      }
      cell.textContent = value.text || "(blank)";
      const source = document.createElement("small");
      source.textContent = "Page " + value.page;
      cell.append(source);
      if (value.bbox) {
        const evidence = document.createElement("details");
        const heading = document.createElement("summary");
        heading.textContent = "Source bounds";
        const box = document.createElement("small");
        box.textContent = ["l", "t", "r", "b"].map(k => Number(value.bbox[k]).toFixed(1)).join(", ") + " pt";
        evidence.append(heading, box);
        cell.append(evidence);
      }
    }
    row.insertCell().textContent = change.kind;
  }
  rows.hidden = report.changes.length === 0;
  download.hidden = false;
}

const buttons = [...document.querySelectorAll("[data-case]")];
async function run(button) {
  if (busy) return;
  busy = true;
  buttons.forEach(item => {
    item.disabled = true;
    item.setAttribute("aria-pressed", String(item === button));
  });
  statusLine.textContent = "Comparing the bundled tables…";
  statusLine.removeAttribute("data-status");
  rows.hidden = true;
  download.hidden = true;
  lastReport = null;
  try {
    const response = await fetch("/api/demo/" + button.dataset.case);
    if (!response.ok) throw new Error("Comparison unavailable.");
    render(await response.json());
  } catch {
    statusLine.dataset.status = "review_needed";
    statusLine.textContent = "This example could not load. Please try again.";
  } finally {
    busy = false;
    buttons.forEach(item => { item.disabled = false; });
  }
}
buttons.forEach(button => {
  button.setAttribute("aria-pressed", "false");
  button.addEventListener("click", () => run(button));
});
download.addEventListener("click", () => {
  if (!lastReport) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(lastReport, null, 2) + "\n"], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "pdf-table-comparison.json";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
