#!/usr/bin/env python3
"""Startet Faelle in der gezogenen Reihenfolge, wartet, wertet aus und haengt das Ergebnis an reproduktion.csv an.
ziehung.csv bleibt unveraendert. Nichts wird ueberschrieben; Ergebnis-Ordner sind je Lauf eindeutig.

bestaetigt  = rot-1..3 scheitern am Zielschritt UND die erwartete Meldung steht im Log (3 von 3),
              gruen laeuft durch
sonst       = nicht_bestaetigt mit Grund. Hoechstens 3 bestaetigte Faelle je Repo (in Rangfolge).

Aufruf: python3 -I reproduzieren.py ORDNER --anzahl N [--klassen lint,typ,test,abhaengigkeit] [--parallel 3]
        --ziel K   hoert je Klasse bei K bestaetigten Faellen auf (Standard 15)"""
import argparse, csv, datetime, json, re, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("ordner", type=Path)
ap.add_argument("--anzahl", type=int, required=True, help="hoechstens so viele Faelle in diesem Aufruf")
ap.add_argument("--klassen", default="abhaengigkeit,lint,typ,test")
ap.add_argument("--parallel", type=int, default=3)
ap.add_argument("--ziel", type=int, default=15)
A = ap.parse_args()
D, REPO = A.ordner, "Davide131297/ci-fix-repro"
ERG = D / "reproduktion.csv"
LOCK = threading.Lock()
FELDER = ["klasse", "rang", "run_id", "repo", "workflow_run", "status", "grund", "zeit"]

def gh(*args, versuche=3):
    for i in range(versuche):
        p = subprocess.run(["gh", *args], capture_output=True, text=True)
        if p.returncode == 0: return p.stdout
        time.sleep(10 * (i + 1))
    return None

def lesen():
    return list(csv.DictReader(ERG.open(encoding="utf-8"))) if ERG.exists() else []

def anhaengen(zeile):
    with LOCK:
        neu = not ERG.exists()
        with ERG.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FELDER, extrasaction="ignore")
            if neu: w.writeheader()
            w.writerow({**zeile, "zeit": datetime.datetime.now().isoformat(timespec="seconds")}); f.flush()

def auswerten(ordner):
    erg = {}
    for p in ordner.glob("*/ergebnis.json"):
        e = json.load(p.open()); erg[e["variante"]] = e
    if len(erg) < 4 and not any(e["ergebnis"] == "zeitlimit" for e in erg.values()):
        return "nicht_bestaetigt", f"nur {len(erg)} von 4 Ergebnissen (Job abgebrochen oder ohne Ergebnis)"
    rot = [erg[f"rot-{i}"] for i in (1, 2, 3)]
    if any(e["ergebnis"] == "zeitlimit" for e in erg.values()): return "nicht_bestaetigt", "Zeitlimit (20 min) im Zielschritt"
    if any(r["ergebnis"] == "vorlauf_fehlgeschlagen" for r in rot) or erg["gruen"]["ergebnis"] == "vorlauf_fehlgeschlagen":
        return "nicht_bestaetigt", "Vorlauf (Schritt vor dem Ziel) scheitert"
    n = sum(r["ergebnis"] == "ziel_fehlgeschlagen" for r in rot)
    if n < 3: return "nicht_bestaetigt", f"nur {n} von 3 Laeufen rot"
    if any(r["fehler_passt"] is False for r in rot): return "nicht_bestaetigt", "rot, aber erwartete Meldung fehlt im Log"
    if erg["gruen"]["ergebnis"] != "ziel_ok": return "nicht_bestaetigt", "gruen: Zielschritt scheitert"
    return "bestaetigt", "" if all(r["fehler_passt"] for r in rot) else "Meldung nicht pruefbar (Fall aus Befehl erkannt)"

def fall(z):
    plan = D / "plaene" / f"{z['run_id']}.json"
    p = json.load(plan.open())
    cmd = ["workflow", "run", "reproduce.yml", "-R", REPO, "-f", f"fall={p['fall']}", "-f", f"repo={p['repo']}",
           "-f", f"rot_sha={p['rot_sha']}", "-f", f"gruen_sha={p['gruen_sha']}", "-f", f"runner={p['runner']}",
           "-f", "plan=" + json.dumps(p["plan"], ensure_ascii=False, separators=(",", ":"))]
    out = gh(*cmd)
    m = re.search(r"/runs/(\d+)", out or "")
    if not m:
        return anhaengen(dict(z, workflow_run="", status="nicht_gestartet", grund="Start fehlgeschlagen"))
    rid = m.group(1)
    print(f"[{z['klasse']} {z['rang']}] {z['repo']}  https://github.com/{REPO}/actions/runs/{rid}", flush=True)
    for _ in range(180):   # bis 60 min
        time.sleep(20)
        o = gh("run", "view", rid, "-R", REPO, "--json", "status", "-q", ".status", versuche=1)
        if o and o.strip() == "completed": break
    else:
        return anhaengen(dict(z, workflow_run=rid, status="nicht_bestaetigt", grund="Zeitlimit beim Warten"))
    ziel = D / "repro" / f"{z['run_id']}-{rid}"
    ziel.mkdir(parents=True, exist_ok=True)
    gh("run", "download", rid, "-R", REPO, "-D", str(ziel))
    status, grund = auswerten(ziel)
    print(f"   -> {z['repo']} {status} {grund}", flush=True)
    anhaengen(dict(z, workflow_run=rid, status=status, grund=grund))

def main():
    zieh = {(z["klasse"], z["run_id"]): z for z in csv.DictReader((D / "ziehung.csv").open(encoding="utf-8"))}
    plaene = [x for x in csv.DictReader((D / "plan_index.csv").open(encoding="utf-8")) if x["status"] == "ok"]
    bisher = lesen()
    fertig = {x["run_id"] for x in bisher}
    pe = D / "ersatz_entfernt.csv"   # nachtraeglich entfernte Faelle (mit Datum und Grund dokumentiert)
    entfernt = {x["run_id"] for x in csv.DictReader(pe.open(encoding="utf-8"))} if pe.exists() else set()
    gueltig = [x for x in bisher if x["status"] == "bestaetigt" and x["run_id"] not in entfernt]
    best = {k: [x for x in gueltig if x["klasse"] == k] for k in A.klassen.split(",")}
    je_repo = {}
    for x in gueltig: je_repo[x["repo"]] = je_repo.get(x["repo"], 0) + 1
    # hoechstens ein Fall je rotem Commit
    rot_sha = lambda rid: json.load((D / "plaene" / f"{rid}.json").open())["rot_sha"]
    shas = {rot_sha(x["run_id"]) for x in gueltig}
    # je Klasse in Rangfolge, abwechselnd zwischen den Klassen
    schlange = {k: sorted((x for x in plaene if x["klasse"] == k and x["run_id"] not in fertig),
                          key=lambda x: int(x["rang"])) for k in best}
    auswahl, bedarf = [], {k: A.ziel - len(best[k]) for k in best}
    while len(auswahl) < A.anzahl and any(schlange[k] and bedarf[k] > 0 for k in schlange):
        for k in schlange:
            while schlange[k] and bedarf[k] > 0 and len(auswahl) < A.anzahl:
                x = schlange[k].pop(0)
                if je_repo.get(x["repo"], 0) >= 3: continue   # Repo-Grenze
                if rot_sha(x["run_id"]) in shas: continue     # derselbe rote Commit schon vorhanden
                shas.add(rot_sha(x["run_id"]))
                je_repo[x["repo"]] = je_repo.get(x["repo"], 0) + 1   # vorsorglich reservieren
                bedarf[k] -= 1; auswahl.append(zieh[(k, x["run_id"])]); break
    print(f"{len(auswahl)} Faelle werden gestartet:", [(z['klasse'], z['rang']) for z in auswahl], flush=True)
    with ThreadPoolExecutor(max(1, A.parallel)) as ex:
        list(ex.map(lambda z: _sicher(z), auswahl))

def _sicher(z):
    try: fall(z)
    except Exception as e:
        print(f"   Fehler bei {z['repo']}: {type(e).__name__}: {e}", flush=True)
        anhaengen(dict(z, workflow_run="", status="nicht_gestartet", grund=f"Skriptfehler {type(e).__name__}: {e}"[:150]))

main()
