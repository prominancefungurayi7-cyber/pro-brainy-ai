"""Turn unittest failures into GitHub annotations: the test name and the last
line of its traceback, so the cause is visible without opening the log."""

import re
import sys

text = open(sys.argv[1], encoding='utf-8', errors='replace').read()
for block in re.split(r'^={50,}$', text, flags=re.M)[1:]:
    parts = re.split(r'^-{50,}$', block, flags=re.M)
    header = parts[0].strip()
    if not re.match(r'(FAIL|ERROR):', header) or len(parts) < 2:
        continue
    body = [line for line in parts[1].splitlines() if line.strip()]
    cause = next((line for line in reversed(body) if not line.startswith(' ')), '')[:400]
    print(f'::error title={header[:150]}::{cause}')
