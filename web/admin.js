"use strict";

const $ = id => document.getElementById(id);
const setup = location.pathname === "/install";
const titles = {server:"Serverübersicht", trains:"Live-Zugübersicht", errors:"Fehlerübersicht",
                logs:"Server- und API-Logs", installation:"Installation"};
let token = "", page = "server", generation = 0, cursor = 0, last = null, timer;
const clock = value => new Date(value).toLocaleString("de-DE");
const text = (id, value, cls = "") => {
  $(id).textContent = value;
  $(id).className = cls;
};
const show = (id, visible) => { $(id).hidden = !visible; };
const stateName = value => ({ready:"Betriebsbereit", degraded:"Eingeschränkt", unavailable:"Nicht verfügbar"}[value]);
const tone = value => ({ready:"good", degraded:"warn", unavailable:"bad"}[value]);
const color = level => ({"Info":"", "Warnung":"warn", "Fehler":"bad"}[level]);
const node = (tag, value, cls) => {
  const result = document.createElement(tag);
  result.textContent = value;
  if (cls) result.className = cls;
  return result;
};
function alertMessage(message = "") {
  const area = token ? "notice" : "error";
  text(area, message);
  show(area, !!message);
}
function displayTime(seconds) {
  const time = [Math.floor(seconds / 3600) % 24, Math.floor(seconds / 60) % 60, seconds % 60]
    .map(x => String(x).padStart(2, "0")).join(":");
  return (seconds >= 86400 ? Math.floor(seconds / 86400) + " T " : "") + time;
}
function row(values, colors = {}) {
  const tr = document.createElement("tr");
  values.forEach((value,i) => tr.append(node("td", value, colors[i])));
  return tr;
}

async function request(path, method = "GET", credential = token) {
  const begin = performance.now();
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const headers = credential ? {Authorization:"Bearer " + credential} : {};
    const response = await fetch("/v1/" + path, {headers, method, cache:"no-store",
      redirect:"error", signal:controller.signal});
    const result = await response.json();
    if (!response.ok) {
      const error = new Error(result.error || "Serverfehler " + response.status);
      error.status = response.status;
      throw error;
    }
    return {result, elapsed:Math.round(performance.now()-begin)};
  } catch (error) {
    if (error.status) throw error;
    throw new Error("Keine Antwort vom Server. Verbindung und Dienst prüfen.");
  } finally { clearTimeout(timeout); }
}

function showTrains(trains) {
  text("count", trains.length);
  const items = trains.map(train => {
    const seconds = Math.abs(train.delay);
    const diff = (train.delay > 0 ? "+" : train.delay < 0 ? "−" : "") +
      Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0") + " min";
    return row([train.number, train.type, train.origin, train.destination, train.location, train.station,
                train.next ?? "Zugende", diff, train.status], {7:train.delay > 0 ? "warn" : "good"});
  });
  $("services").replaceChildren(...items);
  show("noTrains", !trains.length);
}
function displayLogs(data) {
  const events = data.events;
  $("events").replaceChildren(...events.map(item =>
    row([clock(item.created), item.source, item.level, item.description], {2:color(item.level)})));
  text("noEvents", page === "errors" ? "Keine passenden Fehler erfasst." : "Keine passenden Protokolleinträge.");
  show("noEvents", !events.length);
  show("paging", !setup && !!(cursor || data.more));
  $("recent").disabled = !cursor;
  $("older").disabled = !data.more;
  last = events.at(-1)?.id;
}
function installation(info) {
  const existing = info.status === "existing";
  const installed = info.installed || info.status === "installed";
  const running = info.status === "running", failed = info.status === "failed";
  text("installState", installed ? "Installiert" : failed ? "Fehlgeschlagen" : running ? "Läuft" :
    existing ? "Dateien vorhanden" : setup ? "Bereit zum Start" : "Manueller Start",
    installed ? "good" : failed ? "bad" : "");
  show("steps", !existing);
  const steps = setup ? info.steps.map((name,i) => [name, installed || i+1 < info.phase]) : info.checks;
  $("steps").replaceChildren(...steps.map(([name, ok], i) => {
    const li = node("li", name);
    const current = i+1 === info.phase;
    li.append(node("span", ok ? "Geprüft" : !setup ? "Nicht erkannt" :
      current && failed ? "Fehler" : current && running ? "Läuft" : "Ausstehend",
      ok ? "good" : current && failed ? "bad" : ""));
    return li;
  }));
  show("install", setup && info.status === "ready");
  show("progress", setup && (running || failed || installed));
  if (setup) {
    $("progress").max = info.steps.length;
    $("progress").value = installed ? info.steps.length : Math.max(0, info.phase - 1);
    $("progress").setAttribute("aria-label", "Abgeschlossene Installationsschritte");
  }
  text("installHint", installed ? (setup ? "API am Server auf Port 8766 öffnen. Der Zugang steht im Serverterminal." :
    "Die Dienstinstallation ist vorhanden.") : failed ? "Das Serverterminal enthält die genaue Fehlerausgabe." :
    existing ? "Vorhandene Dateien bleiben unverändert. Prüfe den Dienst auf Port 8766." :
    running ? "Fortschritt nach abgeschlossenen Schritten. Das Serverterminal geöffnet lassen." :
    setup ? "Installiert den API-Server unter /opt/stwsim. Bestehende Installationen bleiben unverändert." :
    "Für die Erstinstallation auf dem Linux-Zielsystem sudo python3 -I deploy/setup.py starten und dort Port 8767 unter /install öffnen.");
}
function displayHealth({result:s, elapsed}) {
  text("health", stateName(s.status), tone(s.status));
  text("uptime", displayTime(s.uptime_seconds));
  text("latency", elapsed + " ms");
  text("target", location.host);
  text("database", "Datenbank · " + stateName(s.database.status));
  text("started", "Seit " + clock(s.started_at));
  installation(s.installation);
}
function schedule(fn, delay) {
  clearTimeout(timer);
  timer = setTimeout(fn, delay);
}
async function refresh() {
  const id = ++generation;
  if (!token) return;
  let finished = false;
  try {
    if (setup) {
      const {result} = await request("installation");
      if (id !== generation) return;
      installation(result);
      displayLogs(result);
      finished = ["installed", "existing", "failed"].includes(result.status);
    } else {
      const params = new URLSearchParams({source:$("source").value, level:page === "errors" ? "Fehler" : $("level").value,
        q:$("query").value, before:cursor});
      const [health, trains, logs] = await Promise.all([
        request("monitor"),
        ["server","trains"].includes(page) ? request("trains") : null,
        ["server","errors","logs"].includes(page) ? request("logs?" + params) : null
      ]);
      if (id !== generation) return;
      displayHealth(health);
      if (trains) showTrains(trains.result.trains);
      if (logs) displayLogs(logs.result);
    }
    text("connection", finished ? "Prüfung beendet" : "Erreichbar", finished ? "" : "good");
    text("checked", "Aktualisiert um " + new Date().toLocaleTimeString("de-DE"));
    alertMessage();
  } catch (error) {
    if (id !== generation) return;
    if ([401,403].includes(error.status)) return logout(error.message);
    text("connection", error.status ? "Eingeschränkt" : "Nicht erreichbar", "bad");
    text("health", "Nicht verfügbar", "bad");
    for (const id of ["uptime","started","latency","database","count","checked"]) text(id, "");
    $("services").replaceChildren();
    show("noTrains", false);
    alertMessage(error.message);
  } finally {
    if (!finished && token && generation === id) schedule(refresh, setup ? 1200 : 3000);
  }
}
function navigate() {
  if (!token) return;
  page = setup ? "installation" : Object.hasOwn(titles, location.hash.slice(1)) ? location.hash.slice(1) : "server";
  cursor = 0;
  $("source").value = $("level").value = $("query").value = "";
  text("title", titles[page]);
  text("logTitle", setup ? "Installationsprotokoll" : page === "errors" ? "Fehler" : "Protokoll");
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === "#" + page) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
  show("summary", page === "server");
  show("installation", page === "installation");
  show("trains", page === "server" || page === "trains");
  show("logs", setup || ["server","errors","logs"].includes(page));
  show("level", page !== "errors");
  $("events").replaceChildren();
  document.querySelector("nav").hidden = setup;
  document.querySelector(".filters").hidden = setup;
  window.scrollTo(0,0);
  refresh();
}
function logout(message = "") {
  generation++;
  clearTimeout(timer);
  token = "";
  show("console",false);
  show("logout",false);
  show("login",true);
  $("services").replaceChildren();
  $("events").replaceChildren();
  $("token").value = "";
  alertMessage(message);
  checkConnection();
}
async function checkConnection() {
  try {
    // Vor der Anmeldung keine geschützten API-Endpunkte abrufen.
    const response = await fetch(setup ? "/install" : "/", {
      method:setup ? "GET" : "HEAD", cache:"no-store", redirect:"error", signal:AbortSignal.timeout(8000)
    });
    if (!response.ok) throw new Error();
    if (!token) text("connection","Erreichbar","good");
  } catch {
    if (!token) text("connection","Nicht erreichbar","bad");
  }
}
$("auth").onsubmit = async ev => {
  ev.preventDefault();
  const credential = $("token").value.trim();
  if (!credential) return alertMessage("Token eingeben.");
  const submit = $("auth").querySelector("button");
  submit.disabled = true;
  try {
    await request(setup ? "installation" : "monitor", "GET", credential);
    token = credential;
    $("token").value = "";
    show("login",false);
    show("console",true);
    show("logout",true);
    navigate();
  } catch (error) { alertMessage(error.message); }
  finally { submit.disabled = false; }
};
$("install").onclick = async () => {
  $("install").disabled = true;
  try { await request("installation","POST"); await refresh(); }
  catch (error) { alertMessage(error.message); }
  finally { $("install").disabled = false; }
};
$("logout").onclick = () => logout();
$("query").oninput = $("source").onchange = $("level").onchange = () => {
  cursor = 0;
  generation++;
  schedule(refresh,220);
};
$("recent").onclick = () => { cursor = 0; refresh(); };
$("older").onclick = () => { if (last) { cursor = last; refresh(); } };
$("themeButton").onclick = () => {
  const dark = document.documentElement.classList.toggle("dark");
  localStorage.setItem("stwsim.theme", dark ? "dark" : "light");
};
const mode = localStorage.getItem("stwsim.theme");
document.documentElement.classList.toggle("dark", mode ? mode === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
if (setup) {
  text("loginHeading", "Serverinstallation");
  text("intro","Verwende den temporären Zugang aus dem Linux-Terminal.");
  text("tokenLabel","Installations-Token");
}
window.onhashchange = navigate;
checkConnection();
