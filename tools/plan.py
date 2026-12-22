#!/usr/bin/env python3
"""Plan-Generator: erzeugt je Fall einen Plan fuer .github/workflows/reproduce.yml.
Liest meta.json und failed.log des Falls (lokal) und die Workflow-Datei am roten Commit (GitHub-API, nur lesen).
Ergebnis je Fall: plaene/<run_id>.json oder ein dokumentierter Ausschlussgrund in plan_index.csv.
Nichts wird ueberschrieben (vorhandene Plaene werden uebersprungen).

Aufruf: python3 -I plan.py ORDNER KLASSE [N]
  ORDNER  enthaelt kandidaten.csv, ziehung.csv, faelle/
  KLASSE  lint|typ|test|abhaengigkeit; es werden die ersten N (Standard 40) ziehbaren Faelle in Rangfolge bearbeitet"""
import csv, itertools, json, os, re, subprocess, sys, tempfile
from pathlib import Path

if len(sys.argv) < 3: raise SystemExit(__doc__)
out, klasse = Path(sys.argv[1]), sys.argv[2]
N = int(sys.argv[3]) if len(sys.argv) > 3 else 40
(out / "plaene").mkdir(exist_ok=True)
INDEX = out / "plan_index.csv"

class Aus(Exception): pass

def gh_raw(repo, pfad, sha):
    p = subprocess.run(["gh", "api", f"repos/{repo}/contents/{pfad}?ref={sha}", "-H", "Accept: application/vnd.github.raw"],
                       capture_output=True, timeout=120)
    if p.returncode: raise Aus("Workflow-Datei nicht abrufbar")
    return p.stdout

def yaml_json(daten):
    p = subprocess.run(["ruby", "-ryaml", "-rjson", "-rdate", "-e",
                        "puts JSON.dump(YAML.safe_load(STDIN.read, permitted_classes: [Date, Time, Symbol], aliases: true))"],
                       input=daten, capture_output=True, timeout=60)
    if p.returncode: raise Aus("Workflow-YAML nicht lesbar")
    return json.loads(p.stdout)

def s(v):
    if isinstance(v, bool): return "true" if v else "false"
    if isinstance(v, float) and v.is_integer(): return str(int(v))
    return str(v)

def matrix_kombis(m):
    if m is None: return [{}]
    if not isinstance(m, dict): raise Aus("Matrix ist ein Ausdruck")
    schluessel = [k for k in m if k not in ("include", "exclude")]
    if any(not isinstance(m[k], list) for k in schluessel): raise Aus("Matrix ist ein Ausdruck")
    kombis = [dict(zip(schluessel, v)) for v in itertools.product(*(m[k] for k in schluessel))] if schluessel else []
    for ex in (m.get("exclude") or []):
        kombis = [c for c in kombis if not all(c.get(k) == v for k, v in ex.items())]
    for inc in (m.get("include") or []):
        treffer = [c for c in kombis if all(c.get(k) == inc[k] for k in inc if k in schluessel)]
        if treffer and schluessel:
            for c in treffer:
                for k, v in inc.items():
                    if k not in schluessel: c[k] = v
        else: kombis.append(dict(inc))
    return kombis or [{}]

AUSDRUCK = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")
def rendern(text, ctx):
    """ersetzt nur matrix.*, env.* und runner.os; alles andere bleibt stehen (-> unaufloesbar)"""
    def f(m):
        a = m.group(1)
        if a.startswith("matrix.") and a[7:] in ctx["matrix"]: return s(ctx["matrix"][a[7:]])
        if a.startswith("env.") and a[4:] in ctx["env"] and "${{" not in s(ctx["env"][a[4:]]): return s(ctx["env"][a[4:]])
        if a == "runner.os": return ctx.get("os", m.group(0))
        return m.group(0)
    return AUSDRUCK.sub(f, text) if isinstance(text, str) else text

def runner_os(label):
    l = label.lower()
    return "Linux" if l.startswith("ubuntu") else "Windows" if l.startswith("windows") else "macOS" if l.startswith("macos") else None

def job_finden(wf, api_name):
    treffer = []
    for jid, j in (wf.get("jobs") or {}).items():
        if "uses" in j: continue
        try: kombis = matrix_kombis((j.get("strategy") or {}).get("matrix"))
        except Aus: continue
        for c in kombis:
            ctx = dict(matrix=c, env={})
            if j.get("name"): name = rendern(j["name"], ctx)
            elif c: name = f"{jid} ({', '.join(s(v) for v in c.values())})"
            else: name = jid
            if name == api_name: treffer.append((jid, j, c))
    if len(treffer) != 1: raise Aus("Job nicht eindeutig zuordenbar" if treffer else "Job nicht zuordenbar")
    return treffer[0]

def plan_fuer(fall, r, rang_info):
    ordner = out / "faelle" / f"{r['repo'].replace('/', '__')}__{r['run_id']}"
    meta = json.load(open(ordner / "meta.json"))
    rot, jobs = meta["rot"], meta["jobs"]
    head = (rot.get("head_repository") or {}).get("full_name") or r["repo"]
    # welcher rote Job gehoert zur erkannten Fehlerzeile?
    log = open(ordner / "failed.log", errors="replace").read()
    abschnitte = re.split(r"^===== JOB (\d+) .*? =====\n", log, flags=re.M)
    gesucht = r["fehlerzeile"].replace("(Befehl) ", "")[:60]
    job = jobs[0]
    for jid, text in zip(abschnitte[1::2], abschnitte[2::2]):
        if gesucht and gesucht in text:
            job = next((j for j in jobs if str(j["id"]) == jid), job); break
    steps_api = [x for x in job["steps"] if not re.match(r"(Set up job|Complete job|Post |Initialize containers|Stop containers)", x["name"])]
    fehl = next((i for i, x in enumerate(steps_api) if x["conclusion"] == "failure"), None)
    if fehl is None: raise Aus("kein fehlgeschlagener Schritt in meta.json")
    wfpfad = rot["path"].split("@")[0]
    wf = yaml_json(gh_raw(head, wfpfad, r["sha_rot"]))
    jid, j, comb = job_finden(wf, job["name"])
    if j.get("services") or j.get("container"): raise Aus("Job nutzt services/container")
    labels = j.get("runs-on")
    ctx = dict(matrix=comb, env={**(wf.get("env") or {}), **(j.get("env") or {})})
    runner = rendern(labels if isinstance(labels, str) else "", ctx)
    os_ = runner_os(runner)
    if not os_ or "${{" in runner: raise Aus(f"Runner nicht verfuegbar ({str(labels)[:40]})")
    ctx["os"] = os_
    ctx["env"] = {k: rendern(v, ctx) for k, v in ctx["env"].items()}
    ysteps = j.get("steps") or []
    if len(ysteps) != len(steps_api): raise Aus("Schrittzahl in YAML und Lauf stimmt nicht ueberein")
    standard_dir = ((j.get("defaults") or {}).get("run") or {}).get("working-directory") or \
                   ((wf.get("defaults") or {}).get("run") or {}).get("working-directory")
    schritte, ignoriert, node, pmv, nodefile, tiefe, bunv = [], [], None, None, None, "1", None
    for i in range(fehl + 1):
        y, a = ysteps[i], steps_api[i]
        if i < fehl and a["conclusion"] != "success": continue
        if "uses" in y:
            u = rendern(y["uses"], ctx); w = {k: rendern(v, ctx) for k, v in (y.get("with") or {}).items()}
            if i == fehl: raise Aus("Zielschritt ist eine Action: " + u[:50])
            if u.startswith("./"): raise Aus("lokale Action vor dem Ziel: " + u[:50])
            if u.startswith("actions/checkout") and w.get("fetch-depth") is not None and not w.get("repository") and not w.get("path"):
                tiefe = s(w["fetch-depth"])
            if u.startswith("oven-sh/setup-bun"): bunv = w.get("bun-version")
            if u.startswith("actions/setup-node"): node, nodefile = w.get("node-version"), w.get("node-version-file")
            elif u.startswith("pnpm/action-setup"): pmv = w.get("version")
            else: ignoriert.append(u.split("@")[0])
            continue
        if "run" not in y: raise Aus("Schritt ohne run/uses")
        if y.get("shell") not in (None, "bash", "sh"): raise Aus(f"shell {y.get('shell')} nicht unterstuetzt")
        senv = {k: rendern(v, ctx) for k, v in (y.get("env") or {}).items()}
        cmd = rendern(y["run"], ctx); wd = rendern(y.get("working-directory") or standard_dir, ctx) if (y.get("working-directory") or standard_dir) else ""
        if "${{" in cmd or "${{" in (wd or "") or any("${{" in s(v) for v in senv.values()):
            raise Aus("Platzhalter nicht aufloesbar: " + (AUSDRUCK.search(cmd + (wd or "") + "".join(map(s, senv.values()))) or re.search(".", "?")).group(0)[:40])
        schritte.append(dict(name=y.get("name") or a["name"], run=cmd, dir=wd or "", env=senv))
    alles = "\n".join(x["run"] for x in schritte)
    pm = "pnpm" if re.search(r"\bpnpm\b", alles) else "yarn" if re.search(r"\byarn\b", alles) else "bun" if re.search(r"\bbun\b", alles) else "npm"
    if node and "${{" in str(node): raise Aus("Node-Version nicht aufloesbar")
    erwartet = None if r["fehlerzeile"].startswith("(Befehl)") else re.escape(r["fehlerzeile"][:120])
    plan = dict(node=s(node) if node else "20", pm=pm, pmv=s(pmv) if pmv else (s(bunv) if bunv and pm == "bun" else ""), fetch_depth=tiefe, env=ctx["env"],
                schritte=schritte, erwartet=erwartet, ignoriert=sorted(set(ignoriert)),
                node_geraten=node is None, node_datei=nodefile or "")
    if len(json.dumps(plan)) > 60000: raise Aus("Plan zu gross")
    return dict(fall=r["run_id"], klasse=r["klasse"], repo=head, rot_sha=r["sha_rot"], gruen_sha=r["sha_gruen"],
                runner=runner, plan=plan)

if __name__ == "__main__":
    kand = {x["run_id"]: x for x in csv.DictReader((out / "kandidaten.csv").open(encoding="utf-8"))}
    zieh = [z for z in csv.DictReader((out / "ziehung.csv").open(encoding="utf-8"))
            if z["klasse"] == klasse and not z["ausschlussgrund"]][:N]
    neu = not INDEX.exists()
    erledigt = {x["run_id"] for x in csv.DictReader(INDEX.open())} if not neu else set()
    with INDEX.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if neu: w.writerow(["klasse", "rang", "run_id", "repo", "status", "grund"])
        for z in zieh:
            if z["run_id"] in erledigt: continue
            r = kand[z["run_id"]]
            try:
                p = plan_fuer(z["run_id"], r, z)
                pf = out / "plaene" / f"{z['run_id']}.json"
                if not pf.exists(): pf.write_text(json.dumps(p, indent=1, ensure_ascii=False))
                status, grund = "ok", ""
            except Aus as e: status, grund = "ausgeschlossen", str(e)
            except Exception as e: status, grund = "ausgeschlossen", f"Skriptfehler {type(e).__name__}: {e}"[:150]
            w.writerow([klasse, z["rang"], z["run_id"], z["repo"], status, grund]); f.flush()
            print(z["rang"], z["repo"], status, grund, flush=True)
