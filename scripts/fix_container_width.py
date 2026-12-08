"""Fix Streamlit use_container_width deprecations in dashboard.py."""
import pathlib
import re

p = pathlib.Path("app/dashboard.py")
t = p.read_text(encoding="utf-8")
before = t.count("use_container_width")
t = re.sub(r"use_container_width\s*=\s*True", 'width="stretch"', t)
t = re.sub(r"use_container_width\s*=\s*False", 'width="content"', t)
after = t.count("use_container_width")
p.write_text(t, encoding="utf-8")
print(f"Replaced {before - after} occurrence(s); {after} remaining.")
