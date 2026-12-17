#!/usr/bin/env bash
set -euo pipefail

DRY_RUN=""
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN="--dry-run"
  shift
fi

if [[ "$#" -gt 0 ]]; then
  echo "usage: scripts/sync-skills.sh [--dry-run]" >&2
  exit 2
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILLS=(
  research-craft
  ssot-craft
  understanding-deck
  storyline-craft
  explanation-deck
  pptx-craft
  ssot-retro
  skill-evolve
)

RAW_TARGETS=(
  "$HOME/.codex/skills"
  "$HOME/.claude/skills"
)

# Auto-discover T3 Code Antigravity config/skills directories (including symlinks)
if [[ -d "$HOME/.t3/userdata/providers/antigravity" ]]; then
  while IFS= read -r agy_dir; do
    [[ -n "$agy_dir" ]] && RAW_TARGETS+=("$agy_dir")
  done < <(find "$HOME/.t3/userdata/providers/antigravity" -maxdepth 3 \( -type d -o -type l \) -path '*/config/skills' 2>/dev/null | sort)
fi

if [[ -d "$HOME/.gemini/config/skills" ]]; then
  RAW_TARGETS+=("$HOME/.gemini/config/skills")
fi

# Deduplicate by resolved real directory path while keeping display path
TARGETS=()
SEEN_REALPATHS=()
for candidate in "${RAW_TARGETS[@]}"; do
  [[ -d "$candidate" ]] || continue
  real_dir="$(cd -P "$candidate" && pwd)"
  already_seen=false
  for seen in "${SEEN_REALPATHS[@]:-}"; do
    if [[ "$seen" == "$real_dir" ]]; then
      already_seen=true
      break
    fi
  done
  if [[ "$already_seen" == false ]]; then
    SEEN_REALPATHS+=("$real_dir")
    TARGETS+=("$candidate")
  fi
done

if [[ "${#TARGETS[@]}" -eq 0 ]]; then
  echo "No local agent skill directories found." >&2
  exit 1
fi

for target in "${TARGETS[@]}"; do
  for skill in "${SKILLS[@]}"; do
    src="$REPO_ROOT/skills/$skill/"
    dst="$target/$skill/"
    if [[ -z "$DRY_RUN" ]]; then
      mkdir -p "$dst"
    fi
    rsync -a --delete ${DRY_RUN:+$DRY_RUN} \
      --exclude '__pycache__/' \
      --exclude '.ruff_cache/' \
      --exclude '*.pyc' \
      "$src" "$dst"
  done
  echo "Synced ${#SKILLS[@]} skills -> $target${DRY_RUN:+ (dry-run)}"
done
