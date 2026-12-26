"""Fail if a credential-looking literal appears anywhere in this folder."""
import pathlib
import re
import sys

PATTERNS = [
    "s"+"k-[A-Za-z0-9_-]{16,}",
    "gh"+"p_[A-Za-z0-9]{20,}",
    "github_"+"pat_[A-Za-z0-9_]{20,}",
    "AK"+"IA[0-9A-Z]{16}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "(?i)("+"api"+"[_-]?key|sec"+"ret|pass"+"word)\\s*[:=]\\s*[\"'][^\"']{8,}[\"']",
    "(?i)Bear"+"er\\s+[A-Za-z0-9._-]{24,}",
]
root = pathlib.Path(__file__).resolve().parents[1]
hits = []
for path in root.rglob("*"):
    if path.is_file() and "__pycache__" not in path.parts:
        text = path.read_text(errors="ignore")
        for pattern in PATTERNS:
            if re.search(pattern, text):
                hits.append(str(path.relative_to(root)))
if hits:
    print("Secret-like literals found in:", sorted(set(hits)))
    sys.exit(1)
print("Secret scan clean: no credential literals found.")
