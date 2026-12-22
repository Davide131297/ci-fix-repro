#!/usr/bin/env python3
"""Startet den Workflow reproduce.yml fuer einen Fall.  Aufruf: python3 -I starten.py PLANDATEI [REPO_DIESES_PROJEKTS]"""
import json, subprocess, sys
p = json.load(open(sys.argv[1]))
repo = sys.argv[2] if len(sys.argv) > 2 else "Davide131297/ci-fix-repro"
cmd = ["gh", "workflow", "run", "reproduce.yml", "-R", repo,
       "-f", f"fall={p['fall']}", "-f", f"repo={p['repo']}", "-f", f"rot_sha={p['rot_sha']}",
       "-f", f"gruen_sha={p['gruen_sha']}", "-f", f"runner={p['runner']}",
       "-f", "plan=" + json.dumps(p["plan"], ensure_ascii=False, separators=(",", ":"))]
r = subprocess.run(cmd, capture_output=True, text=True)
print(r.stdout.strip(), r.stderr.strip())
if r.returncode: raise SystemExit(f"Start fehlgeschlagen (Exitcode {r.returncode})")
