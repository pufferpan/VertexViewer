"""Rebuild names from the currently selected game, without external helper files."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.game_text import scan, cache_path

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    result = scan(force=args.force, progress=lambda s: print(s, flush=True))
    print(json.dumps(dict(file=str(cache_path()), count=len(result['map']),
                         source=result['source']), ensure_ascii=False), flush=True)
