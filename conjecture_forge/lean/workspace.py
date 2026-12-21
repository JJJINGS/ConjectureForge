"""Lean 4 toolchain & Lake workspace management."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional


class LeanWorkspace:
    """Manages the Lean 4 project (`lean_workspace/`) for fast kernel verification."""

    def __init__(self, project_root: Optional[Path] = None) -> None:
        if project_root is None:
            project_root = Path(__file__).resolve().parents[2] / "lean_workspace"
        self.project_root = project_root.resolve()

    @staticmethod
    def find_elan_bin(tool: str) -> Optional[str]:
        found = shutil.which(tool)
        if found:
            return found
        cand = Path.home() / ".elan" / "bin" / tool
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
        return None

    @property
    def lean_bin(self) -> Optional[str]:
        return self.find_elan_bin("lean")

    @property
    def lake_bin(self) -> Optional[str]:
        return self.find_elan_bin("lake")

    def is_available(self) -> bool:
        return bool(self.lean_bin and self.lake_bin)

    def get_version(self) -> str:
        if not self.lean_bin:
            return "Lean 4 not installed"
        proc = subprocess.run([self.lean_bin, "--version"], capture_output=True, text=True, timeout=10)
        return (proc.stdout or proc.stderr).strip().splitlines()[0] if (proc.stdout or proc.stderr) else "unknown"

    def ensure_built(self, timeout_sec: int = 120) -> tuple[bool, str]:
        if not self.lake_bin:
            return False, "Lake binary not found (`~/.elan/bin/lake`). Install elan first."
        src = self.project_root / "ConjectureForge" / "Prelude.lean"
        olean = self.project_root / ".lake" / "build" / "lib" / "lean" / "ConjectureForge" / "Prelude.olean"
        if olean.exists() and (not src.exists() or olean.stat().st_mtime >= src.stat().st_mtime):
            return True, "ConjectureForge.Prelude up-to-date"
        proc = subprocess.run(
            [self.lake_bin, "build"],
            cwd=str(self.project_root),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout).strip()
        return True, "Built ConjectureForge.Prelude successfully"

    def scratch_dir(self) -> Path:
        d = self.project_root / "Scratch"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def verified_dir(self) -> Path:
        d = self.project_root / "Verified"
        d.mkdir(parents=True, exist_ok=True)
        return d
