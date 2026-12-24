import os

# Demo-mode streaming delay off in tests; production default stays 0.03s.
os.environ.setdefault("DEMO_TOKEN_DELAY", "0")
