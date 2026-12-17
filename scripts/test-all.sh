#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "==> [1/7] Running pytest (tests/)"
uv run --with pytest --with pyyaml --with jsonschema --with python-pptx --with 'pymupdf>=1.24,<2' --with fonttools \
  python -m pytest -q -p no:cacheprovider tests

echo "==> [2/7] Checking eval metadata"
python3 scripts/check-evals.py

echo "==> [3/7] Running ssot-craft unittests"
uv run --with pyyaml python -m unittest discover -s skills/ssot-craft/scripts -p 'test_*.py'

echo "==> [4/7] Running pptx-craft unittests"
uv run --with pyyaml --with python-pptx --with 'pymupdf>=1.24,<2' --with fonttools \
  python -m unittest discover -s skills/pptx-craft/scripts -p 'test_*.py'

echo "==> [5/7] Running script selftests (pptx_lint, extract_ssot_feedback & evolve_ledger)"
uv run --with pyyaml --with python-pptx --with 'pymupdf>=1.24,<2' --with fonttools \
  python skills/pptx-craft/scripts/pptx_lint.py --selftest
python3 skills/ssot-retro/scripts/extract_ssot_feedback.py --selftest
python3 skills/skill-evolve/scripts/evolve_ledger.py --selftest

echo "==> [6/7] Validating all packs & overlays against pack.schema.yaml"
uv run --with pyyaml --with jsonschema python -c "
from pathlib import Path
import yaml, jsonschema
root = Path('skills/ssot-craft/assets/packs')
schema = yaml.safe_load((root / 'pack.schema.yaml').read_text())
jsonschema.Draft202012Validator.check_schema(schema)
v = jsonschema.Draft202012Validator(schema)
count = 0
for p in sorted(root.rglob('*.yaml')):
    if p.name == 'pack.schema.yaml':
        continue
    v.validate(yaml.safe_load(p.read_text()))
    count += 1
print(f'PACKS OK: {count} pack/overlay YAML(s) validated')
"

echo "==> [7/7] Running confidentiality & M&A buyer-bias hygiene scan"
python3 -c "
import re, sys
from pathlib import Path
pat = re.compile(r'(?<!売り手・)買い手|取得対価|提示価格|支配権変更|買収後も|循環決済|未納品')
hits = []
for root in (
    Path('skills/ssot-craft/assets/packs'),
    Path('skills/ssot-craft/assets/templates'),
    Path('tests/fixtures_v2'),
):
    for p in sorted(root.rglob('*.yaml')):
        for lineno, line in enumerate(p.read_text().splitlines(), 1):
            if pat.search(line):
                hits.append(f'{p}:{lineno}: {line}')
if hits:
    print('ERROR: Forbidden client/case or M&A buyer-bias string detected!', file=sys.stderr)
    print('\n'.join(hits), file=sys.stderr)
    sys.exit(1)
print('HYGIENE OK: zero client/case or M&A buyer-bias leaks')
"
if ! hygiene_out="$(python3 skills/skill-evolve/scripts/evolve_ledger.py hygiene-scan --paths skills/skill-evolve --builtin-patterns 2>&1)"; then
  echo "ERROR: skill-evolve built-in hygiene scan failed:" >&2
  echo "$hygiene_out" >&2
  exit 1
fi
echo "SKILL-EVOLVE HYGIENE OK: zero built-in pattern leaks in skills/skill-evolve"

echo "ALL CHECKS PASSED"
