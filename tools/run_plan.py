#!/usr/bin/env python3
"""Fuehrt die Schritte eines Falls nacheinander aus (wie der urspruengliche Job) und schreibt ergebnis.json.
Der letzte Schritt ist der urspruenglich fehlgeschlagene Schritt ('ziel').
Ergebnis:
  ziel_fehlgeschlagen  - Vorlauf ok, Zielschritt schlaegt fehl      (erwartet bei rot-*)
  ziel_ok              - alle Schritte erfolgreich                  (erwartet bei gruen)
  vorlauf_fehlgeschlagen - ein Schritt VOR dem Ziel scheitert       (Fall nicht auswertbar)"""
import json, os, re, subprocess, sys, time

plan = json.loads(os.environ["PLAN"])
variante = os.environ["VARIANTE"]
erg = dict(variante=variante, ergebnis="", schritte=[], fehler_passt=None)
LIMIT = 20 * 60   # je Schritt

def speichern():
    json.dump(erg, open("ergebnis.json", "w"), indent=1, ensure_ascii=False)

ziel = len(plan["schritte"]) - 1
for i, s in enumerate(plan["schritte"]):
    cwd = os.path.join("src", s.get("dir") or "")
    env = {**os.environ, **{k: str(v) for k, v in {**(plan.get("env") or {}), **(s.get("env") or {})}.items()}}
    for k in ("PLAN", "VARIANTE"): env.pop(k, None)
    t = time.time()
    try:
        p = subprocess.run(["bash", "-eo", "pipefail", "-c", s["run"]], cwd=cwd, env=env,
                           capture_output=True, text=True, errors="replace", timeout=LIMIT)
        code, out = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired as e:
        code, out = 124, "ZEITLIMIT\n" + str(e.stdout or "")[-2000:]
    print(f"--- Schritt {i} {'(Ziel)' if i == ziel else ''} Exitcode {code}\n{out[-3000:]}", flush=True)
    erg["schritte"].append(dict(nr=i, name=s.get("name", ""), exitcode=code, sekunden=round(time.time() - t),
                                ende=out[-1500:]))
    if code != 0:
        erg["ergebnis"] = "ziel_fehlgeschlagen" if i == ziel else "vorlauf_fehlgeschlagen"
        if i == ziel and plan.get("erwartet"):
            erg["fehler_passt"] = bool(re.search(plan["erwartet"], out))
        speichern()
        sys.exit(0)   # der Job soll nicht rot werden; das Ergebnis steht in ergebnis.json
erg["ergebnis"] = "ziel_ok"
speichern()
