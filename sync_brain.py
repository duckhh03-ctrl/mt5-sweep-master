"""
Sync Brain Intelligence to GitHub
==================================
Chạy sau mỗi session trading hoặc weekly.
Commit learned_rules.json + calibration.json → GitHub.
Account mới git pull → có brain thông minh nhất.

Usage:
    python3 sync_brain.py              # Sync now
    python3 sync_brain.py --show       # Show current brain state
    python3 sync_brain.py --reset      # Reset brain to defaults

Crontab (auto sync mỗi ngày 21:00 UTC):
    0 21 * * * cd /path/to/mt5-sweep-master && python3 sync_brain.py
"""

import os
import sys
import json
import subprocess
from pathlib import Path

BASE = Path(__file__).parent
BRAIN_DIR = BASE / "data" / "brain"
RULES_FILE = BRAIN_DIR / "learned_rules.json"
CAL_FILE = BRAIN_DIR / "calibration.json"


def show_brain():
    """Show current brain intelligence."""
    if not RULES_FILE.exists():
        print("  Brain chưa có data. Chạy bot trước.")
        return

    with open(RULES_FILE) as f:
        rules = json.load(f)

    print(f"\n  {'='*60}")
    print(f"  🧠 BRAIN INTELLIGENCE — v{rules.get('version', 1)}")
    print(f"  {'='*60}")
    print(f"  Updated:       {rules.get('updated', 'never')}")
    print(f"  Trades learned: {rules.get('total_trades_learned', 0)}")
    print(f"  Mode:          {rules.get('current_mode', 'NORMAL')}")
    print(f"  Risk mult:     {rules.get('risk_multiplier', 1.0)}")
    print(f"  SL mult:       {rules.get('optimal_sl_mult', 1.0)}")
    print(f"  TP mult:       {rules.get('optimal_tp_mult', 1.0)}")

    print(f"\n  Hour Stats:")
    for h, s in sorted(rules.get("hour_stats", {}).items()):
        total = s["wins"] + s["losses"]
        wr = 100 * s["wins"] / max(total, 1)
        bar = "█" * int(wr / 10) + "░" * (10 - int(wr / 10))
        print(f"    h={h:>2}: {s['wins']}W/{s['losses']}L = {wr:>5.1f}% {bar}")

    wp = rules.get("winning_patterns", [])
    lp = rules.get("losing_patterns", [])
    if wp:
        print(f"\n  Winning Patterns ({len(wp)}):")
        for p in wp[-3:]:
            print(f"    ✅ {p.get('pattern', '')} (${p.get('pnl', 0):+.1f})")
    if lp:
        print(f"\n  Losing Patterns ({len(lp)}):")
        for p in lp[-3:]:
            print(f"    ❌ {p.get('pattern', '')} (${p.get('pnl', 0):+.1f})")

    notes = rules.get("brain_notes", "")
    if notes:
        print(f"\n  Brain Notes: {notes}")

    # Calibration
    if CAL_FILE.exists():
        with open(CAL_FILE) as f:
            cal = json.load(f)
        buckets = cal.get("confidence_buckets", {})
        if buckets:
            print(f"\n  Confidence Calibration:")
            for k, v in sorted(buckets.items()):
                if v["predicted"] >= 2:
                    actual = 100 * v["actual_wins"] / max(v["predicted"], 1)
                    print(f"    {k}%: predicted={v['predicted']}, actual_WR={actual:.0f}%")

    print()


def sync_to_github():
    """Commit brain intelligence to GitHub."""
    if not RULES_FILE.exists():
        print("  No brain data to sync.")
        return

    with open(RULES_FILE) as f:
        rules = json.load(f)

    version = rules.get("version", 1)
    trades = rules.get("total_trades_learned", 0)

    # Git add intelligence files
    files_to_add = []
    if RULES_FILE.exists():
        files_to_add.append(str(RULES_FILE))
    if CAL_FILE.exists():
        files_to_add.append(str(CAL_FILE))

    if not files_to_add:
        print("  No files to sync.")
        return

    try:
        # Check if there are changes
        result = subprocess.run(
            ["git", "diff", "--name-only"] + files_to_add,
            capture_output=True, text=True, cwd=str(BASE)
        )

        # Also check untracked
        result2 = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"] + files_to_add,
            capture_output=True, text=True, cwd=str(BASE)
        )

        changed = result.stdout.strip() or result2.stdout.strip()
        if not changed:
            print("  Brain unchanged since last sync. Skipping.")
            return

        # Stage
        subprocess.run(["git", "add"] + files_to_add, cwd=str(BASE), check=True)

        # Commit
        msg = (f"brain: v{version} — {trades} trades learned | "
               f"SL×{rules.get('optimal_sl_mult', 1.0)} "
               f"TP×{rules.get('optimal_tp_mult', 1.0)} "
               f"Risk×{rules.get('risk_multiplier', 1.0)}")

        subprocess.run(
            ["git", "commit", "-m", msg],
            cwd=str(BASE), check=True
        )

        # Push
        subprocess.run(
            ["git", "push", "origin", "main"],
            cwd=str(BASE), check=True
        )

        print(f"  ✅ Brain v{version} synced to GitHub ({trades} trades learned)")

    except subprocess.CalledProcessError as e:
        print(f"  ❌ Git error: {e}")
    except Exception as e:
        print(f"  ❌ Error: {e}")


def pull_latest_brain():
    """Pull latest brain intelligence from GitHub."""
    try:
        subprocess.run(
            ["git", "pull", "origin", "main"],
            cwd=str(BASE), check=True
        )
        if RULES_FILE.exists():
            with open(RULES_FILE) as f:
                rules = json.load(f)
            print(f"  ✅ Brain v{rules.get('version', 1)} pulled "
                  f"({rules.get('total_trades_learned', 0)} trades learned)")
        else:
            print("  Brain files not found after pull. Starting fresh.")
    except Exception as e:
        print(f"  ❌ Pull error: {e}")


def main():
    if len(sys.argv) > 1:
        if sys.argv[1] == "--show":
            show_brain()
        elif sys.argv[1] == "--reset":
            if RULES_FILE.exists():
                os.remove(RULES_FILE)
            if CAL_FILE.exists():
                os.remove(CAL_FILE)
            print("  Brain reset to defaults.")
        elif sys.argv[1] == "--pull":
            pull_latest_brain()
        else:
            print("Usage: python3 sync_brain.py [--show|--reset|--pull]")
    else:
        print("  Syncing brain intelligence to GitHub...")
        sync_to_github()


if __name__ == "__main__":
    main()
