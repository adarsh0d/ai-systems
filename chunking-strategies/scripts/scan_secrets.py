"""Fail if a credential literal sneaks into the tree. No keys are needed
anywhere in this system, so any match is a bug."""
import re
import sys
from pathlib import Path

PATTERNS = [re.compile(p) for p in (
    r"sk-[A-Za-z0-9_-]{16,}", r"ghp_[A-Za-z0-9]{20,}",
    r"AKIA[0-9A-Z]{16}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"(?i)(api[_-]?key|secret|password|token)\s*=\s*['\"][^'\"]{8,}['\"]",
)]
ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    bad = []
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix in {".py", ".md", ".toml", ".yml",
                                              ".yaml", ".txt", ".example"}:
            if path == Path(__file__):
                continue
            for i, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
                if any(p.search(line) for p in PATTERNS):
                    bad.append(f"{path.relative_to(ROOT)}:{i}")
    print("secret scan: " + ("FAIL " + ", ".join(bad) if bad else "clean"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
