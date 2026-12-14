"use strict";
const form = document.querySelector("#compare");
const statusLine = document.querySelector("#status");
const rows = document.querySelector("#rows");
const body = rows.querySelector("tbody");
const download = document.querySelector("#download");
const maxFile = 1_310_720;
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

function encode(file) {
  if (!file || file.size > maxFile) throw new Error("Choose two PDFs, each no larger than 1.25 MiB.");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(new Error("Could not read the selected file."));
    reader.readAsDataURL(file);
  });
}

async function run(build) {
  if (busy) return;
  busy = true;
  const buttons = document.querySelectorAll("form button");
  buttons.forEach(button => { button.disabled = true; });
  statusLine.textContent = "Comparing the selected tables…";
  statusLine.removeAttribute("data-status");
  rows.hidden = true;
  download.hidden = true;
  lastReport = null;
  try {
    const response = await fetch("/private/compare", {method: "POST", headers: {"Content-Type": "application/json", "X-PDFGate-Request": "compare-v1"},
      body: JSON.stringify(await build())});
    render(await response.json());
  } catch (error) {
    statusLine.dataset.status = "review_needed";
    statusLine.textContent = error instanceof TypeError ? "Could not reach the private comparison service." : error.message;
  } finally {
    busy = false;
    buttons.forEach(button => { button.disabled = false; });
  }
}

form.addEventListener("submit", event => {
  event.preventDefault();
  const input = new FormData(form);
  run(async () => {
    const values = await Promise.all(["before", "after"].map(async side => ({
      pdf: await encode(input.get(side + "_pdf")),
      page: Number(input.get(side + "_page")),
      table: input.get(side + "_table") ? Number(input.get(side + "_table")) : null
    })));
    return {before: values[0], after: values[1]};
  });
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
