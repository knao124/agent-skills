# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6,<7", "jsonschema[format]>=4.20,<5", "pymupdf>=1.24,<2"]
# ///
from functools import partial

from contract import (
    check_evidence,
    check_story,
    cli,
    load_files,
    need,
    require_files,
    validate_pair,
)


def domain(a, d, files, done):
    if "evidence" in a:
        check_evidence(a["evidence"])
    check_story(d, a.get("evidence"))
    need(
        a["audience"] == d["audience"] and a["purpose"] == d["purpose"], "AUDIENCE", "聞き手と目的"
    )
    if done:
        require_files(files, "md")


pair = partial(validate_pair, domain)
load_pair = partial(load_files, pair)
if __name__ == "__main__":
    cli(load_pair)
