(function () {
  const $ = (id) => document.getElementById(id);
  let lib = {}, cams = [], n = 0;
  const num = (v, d) => (v === "" || v == null || isNaN(+v) ? d : +v);
  const fmtLabel = (e) => e.codec + (e.resolution ? " " + e.resolution : e.w ? " " + e.w + "x" + e.h : "") + (e.fps ? " @" + e.fps : "") + (e.setting ? " (" + e.setting + ")" : "") + (e.verified ? "" : " [rank " + e.rank + (e.method === "published" ? "" : ", estimated") + "]");
  function camHtml(i) {
    const makers = [...new Set(cams.map((c) => c.maker))].sort();
    return '<div class="cam" data-i="' + i + '"><div class="row"><div><label>Name</label><input class="f-label" value="Cam ' + String.fromCharCode(65 + i) + '"></div>' +
      '<div><label>Maker</label><select class="f-maker">' + makers.map((m) => "<option>" + m + "</option>").join("") + "</select></div>" +
      '<div style="grid-column:span 2"><label>Camera</label><select class="f-camera"></select></div></div><div class="row">' +
      '<div style="grid-column:span 3"><label>Codec / size / frame rate / setting (from the library)</label><select class="f-entry"></select></div>' +
      '<div><label>Width</label><input class="f-w" type="number" placeholder="row"></div><div><label>Height</label><input class="f-h" type="number" placeholder="row"></div>' +
      '<div><label>Frame rate</label><input class="f-fps" type="number" step="0.001" placeholder="row"></div>' +
      '<div><label>Audio channels</label><input class="f-audio" type="number" value="2"></div><div><label>Hours (this camera)</label><input class="f-hours" type="number" step="0.25" placeholder="default"></div></div></div>';
  }
  function wire(el) {
    const mk = el.querySelector(".f-maker"), cm = el.querySelector(".f-camera"), en = el.querySelector(".f-entry");
    const fillCams = () => { cm.innerHTML = cams.filter((c) => c.maker === mk.value).map((c) => "<option value=\"" + c.family.replace(/"/g, "&quot;") + "\">" + c.family + "</option>").join(""); fillFmts(); };
    const fillFmts = async () => {
      const j = await (await fetch("/api/calc/formats?camera=" + encodeURIComponent(cm.value))).json();
      en.innerHTML = j.formats.map((e) => "<option value=\"" + e.id + "\">" + fmtLabel(e) + "</option>").join(""); calc();
    };
    mk.onchange = fillCams; cm.onchange = fillFmts; en.onchange = calc;
    el.querySelectorAll("input").forEach((i) => (i.oninput = calc));
    fillCams();
  }
  function setup() {
    return [...document.querySelectorAll(".cam")].map((c) => ({
      label: c.querySelector(".f-label").value, entry: c.querySelector(".f-entry").value, w: num(c.querySelector(".f-w").value), h: num(c.querySelector(".f-h").value),
      fps: num(c.querySelector(".f-fps").value), audio_ch: num(c.querySelector(".f-audio").value, 0), hours: num(c.querySelector(".f-hours").value, num($("hours").value, 1)),
    })).map((c) => { Object.keys(c).forEach((k) => c[k] === undefined && delete c[k]); return c; });
  }
  async function calc() {
    const body = { cameras: setup(), hours_per_day: num($("hours").value, 1), days: num($("days").value, 1), card_gb: num($("card").value, 512), copies: num($("copies").value, 2), drive_mbs: num($("mbs").value, 0) };
    const r = await fetch("/api/calc/plan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!r.ok) { $("out").innerHTML = '<p class="bad">' + (j.error || "error") + "</p>"; return; }
    const rows = j.cameras.map((c) => "<tr><td>" + c.label + "</td><td>" + c.mbps + "</td><td><b>" + c.GB_min + "</b></td><td>" + c.GB_hour + "</td><td>" + c.GB_day + "</td><td>" + c.card_minutes + " min</td><td>" + c.cards_day +
      '</td><td class="' + (c.verified ? "ok" : "est") + '">' + c.method + (c.verified ? " (verified)" : "") + "</td></tr>").join("");
    $("out").innerHTML = '<p>Predicted data per minute, all cameras: <span class="big">' + j.total_GB_min + " GB/min</span> &nbsp; " + j.total_GB_hour + " GB/h &nbsp; " + j.total_GB_day + " GB per day" +
      (j.days > 1 ? " &nbsp; " + j.total_GB_shoot + " GB per shoot (" + j.days + " days)" : "") + "</p><p>Space for " + j.copies + " copies: <b>" + j.space_needed_GB + " GB</b>" +
      (j.offload_minutes_day != null ? " &nbsp; Offload of one day at " + j.drive_mbs + " MB/s: <b>" + j.offload_minutes_day + " min</b>" : "") + "</p>" +
      "<table><tr><th>Camera</th><th>Mbps</th><th>GB/min</th><th>GB/h</th><th>GB/day</th><th>Per " + j.card_gb + " GB card</th><th>Cards/day</th><th>Basis</th></tr>" + rows + "</table>" +
      (j.unverified_rows ? '<p class="est">' + j.unverified_rows + " row(s) are not matched against the maker's own tool yet (Basis says published or estimated).</p>" : "");
  }
  function add() { $("cams").insertAdjacentHTML("beforeend", camHtml(n++)); wire($("cams").lastElementChild); }
  fetch("/api/calc/cameras").then((r) => r.json()).then((c) => {
    cams = c.cameras; $("lib").textContent = c.library; add();
    ["hours", "days", "card", "copies", "mbs"].forEach((id) => ($(id).oninput = calc)); $("add").onclick = add;
  });
})();
