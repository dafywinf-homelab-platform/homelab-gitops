"""Validate homelab-gitops before it reaches the cluster.

1. Every YAML file parses.
2. Every directory with a kustomization.yaml builds, and the output passes kubeconform (CRDs via the datreeio catalog).
3. Every Argo CD Application passes kubeconform.
4. Every Helm chart an Application references exists at that version in its repository.

Usage: python3 .github/scripts/validate.py   (needs kubectl, kubeconform, helm on PATH)
"""
import pathlib
import subprocess
import sys
import tempfile

import yaml

CATALOG = "https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
# CRD objects themselves have no schema to check against; the resources that use them are still checked
KUBECONFORM = ["kubeconform", "-strict", "-summary", "-skip", "CustomResourceDefinition", "-schema-location", "default", "-schema-location", CATALOG]
failures = []


def run(cmd, stdin=None, cwd=None):
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, cwd=cwd)
    return r.returncode, (r.stdout + r.stderr).strip()


files = sorted(p for p in pathlib.Path(".").rglob("*.y*ml") if ".git" not in p.parts and p.suffix in (".yaml", ".yml"))
docs = {}
for f in files:
    try:
        docs[f] = [d for d in yaml.safe_load_all(f.read_text()) if d]
    except yaml.YAMLError as e:
        failures.append(f"{f}: YAML does not parse: {e}")
print(f"1. {len(files)} YAML files parsed")

kdirs = sorted({f.parent for f in files if f.name == "kustomization.yaml"})
for d in kdirs:
    code, out = run(["kubectl", "kustomize", str(d)])
    if code:
        failures.append(f"{d}: kustomize build failed: {out[-500:]}")
        continue
    code, res = run(KUBECONFORM + ["-"], stdin=out)
    if code:
        failures.append(f"{d}: kubeconform: {res[-800:]}")
print(f"2. {len(kdirs)} Kustomize directories built and checked")

apps = [(f, d) for f, ds in docs.items() for d in ds if d.get("kind") == "Application"]
code, res = run(KUBECONFORM + [str(f) for f in sorted({f for f, _ in apps})])
if code:
    failures.append(f"Applications: kubeconform: {res[-800:]}")
print(f"3. {len(apps)} Applications checked")

charts = set()
for f, app in apps:
    spec = app.get("spec", {})
    for src in [spec.get("source")] + list(spec.get("sources") or []):
        if src and src.get("chart"):
            charts.add((src["repoURL"], src["chart"], src["targetRevision"], str(f)))
for repo, chart, version, f in sorted(charts):
    # From an empty directory: helm treats the chart name as a local path first (this repo has a sealed-secrets/)
    code, out = run(["helm", "show", "chart", "--repo", repo, chart, "--version", version], cwd=tempfile.gettempdir())
    if code:
        failures.append(f"{f}: chart {chart} {version} not found in {repo}: {out[-300:]}")
print(f"4. {len(charts)} Helm chart versions resolved")

if failures:
    print("\nFAILED:")
    for x in failures:
        print(" -", x)
    sys.exit(1)
print("\nAll checks passed")
