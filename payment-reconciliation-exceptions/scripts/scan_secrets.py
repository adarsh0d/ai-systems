"""Fail if credential-looking literals appear in the tree. Env names are fine."""
import pathlib, re, sys
pat = re.compile(r"(sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
                 r"(api[_-]?key|secret|password)\s*[:=]\s*['\"][^'\"]{8,}['\"])", re.I)
bad = []
for p in pathlib.Path(".").rglob("*"):
    if p.is_file() and p.suffix in {".py", ".md", ".toml", ".yml", ".yaml", ".html", ".example"} \
       and "__pycache__" not in str(p) and p.name != "scan_secrets.py":
        if pat.search(p.read_text(errors="ignore")):
            bad.append(str(p))
print("secret scan:", "CLEAN" if not bad else f"FOUND in {bad}")
sys.exit(1 if bad else 0)
