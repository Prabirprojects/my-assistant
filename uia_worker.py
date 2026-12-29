"""Persistent, invisible Windows UI Automation worker (10x-30x faster than spawning PowerShell).

Starts a single hidden powershell.exe with UIAutomationClient pre-loaded (CREATE_NO_WINDOW)
and exchanges single-line JSON requests/responses over stdin/stdout.
Auto-restarts cleanly if the worker ever exits or times out.
"""

from __future__ import annotations

import json
import subprocess
import threading
from typing import Any

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_WORKER_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
[Console]::InputEncoding  = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Find-UIEl($targetName, $winQuery, $ctName, $allowEdit) {
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $allWins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
    $candidates = @()
    for ($i = 0; $i -lt $allWins.Count; $i++) {
        $w = $allWins.Item($i)
        $wn = $w.Current.Name
        if (-not $winQuery -or ($wn -like "*$winQuery*")) {
            $candidates += $w
        }
    }
    if ($winQuery -match 'whatsapp') {
        $candidates = @($candidates | Sort-Object { if ($_.Current.ClassName -eq 'Chrome_WidgetWin_1') { 0 } else { 1 } })
    }
    $bestScore = -1
    $bestObj = $null
    foreach ($w in $candidates) {
        $els = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        for ($j = 0; $j -lt $els.Count; $j++) {
            $el = $els.Item($j)
            if ($el.Current.IsOffscreen) { continue }
            $en = $el.Current.Name
            if (-not $en) { continue }
            $ct = $el.Current.ControlType.ProgrammaticName -replace '^ControlType\.', ''
            if (-not $allowEdit -and $ct -eq 'Edit') { continue }
            if ($ct -eq 'Document' -or $ct -eq 'Window') { continue }
            $r = $el.Current.BoundingRectangle
            if ($r.Width -le 4 -or $r.Height -le 4 -or [double]::IsInfinity($r.X) -or $r.X -lt -20 -or $r.Y -lt -20) { continue }
            if ($r.Width -gt 2200 -and $r.Height -gt 1200) { continue }
            $matchScore = 0
            if ($en -ieq $targetName) { $matchScore = 100 }
            elseif ($en -like "*$targetName*") { $matchScore = 60 }
            else { continue }
            if ($ctName -and ($ct -ieq $ctName)) { $matchScore += 30 }
            if ($ct -in @('Button', 'Hyperlink', 'MenuItem', 'ListItem', 'TabItem')) { $matchScore += 25 }
            elseif ($ct -eq 'Image') { $matchScore += 15 }
            elseif ($ct -eq 'Group') { $matchScore += 5 }
            if ($r.Y -gt 160) { $matchScore += 8 }
            if ($matchScore -gt $bestScore) {
                $bestScore = $matchScore
                $xi = [int]$r.X; $yi = [int]$r.Y; $wi = [int]$r.Width; $hi = [int]$r.Height
                $bestObj = @{
                    status = 'ok'
                    name = [string]$en
                    control_type = [string]$ct
                    window = [string]$w.Current.Name
                    cx = [int]($xi + [int]($wi / 2))
                    cy = [int]($yi + [int]($hi / 2))
                    rect = @($xi, $yi, $wi, $hi)
                }
            }
        }
    }
    if ($bestObj) { return $bestObj }
    # Fallback: context menus / popups in Electron, WebView2, and WinUI often live in separate unnamed top-level HWNDs
    if ($winQuery) {
        $popupWins = @()
        for ($i = 0; $i -lt $allWins.Count; $i++) {
            $pw = $allWins.Item($i)
            $pn = $pw.Current.Name
            $pc = $pw.Current.ClassName
            if (-not $pn -or $pc -match 'Popup|Menu|DropDown|Xaml_WindowedPopupClass|Chrome_WidgetWin') {
                if ($candidates -notcontains $pw) { $popupWins += $pw }
            }
        }
        foreach ($pw in $popupWins) {
            $els = $pw.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
            for ($j = 0; $j -lt $els.Count; $j++) {
                $el = $els.Item($j)
                if ($el.Current.IsOffscreen) { continue }
                $en = $el.Current.Name
                if (-not $en) { continue }
                $ct = $el.Current.ControlType.ProgrammaticName -replace '^ControlType\.', ''
                if ($ct -notin @('MenuItem', 'Button', 'ListItem', 'Text', 'Hyperlink')) { continue }
                $r = $el.Current.BoundingRectangle
                if ($r.Width -le 4 -or $r.Height -le 4 -or [double]::IsInfinity($r.X) -or $r.X -lt -20 -or $r.Y -lt -20) { continue }
                $matchScore = 0
                if ($en -ieq $targetName) { $matchScore = 100 }
                elseif ($en -like "*$targetName*") { $matchScore = 60 }
                else { continue }
                if ($ctName -and ($ct -ieq $ctName)) { $matchScore += 30 }
                if ($matchScore -gt $bestScore) {
                    $bestScore = $matchScore
                    $xi = [int]$r.X; $yi = [int]$r.Y; $wi = [int]$r.Width; $hi = [int]$r.Height
                    $bestObj = @{
                        status = 'ok'
                        name = [string]$en
                        control_type = [string]$ct
                        window = [string]$pw.Current.Name
                        cx = [int]($xi + [int]($wi / 2))
                        cy = [int]($yi + [int]($hi / 2))
                        rect = @($xi, $yi, $wi, $hi)
                    }
                }
            }
        }
        if ($bestObj) { return $bestObj }
    }
    return @{ status = 'not_found'; name = $targetName; window_query = $winQuery }
}

while ($null -ne ($line = [Console]::In.ReadLine())) {
    if (-not $line.Trim()) { continue }
    try {
        $req = $line | ConvertFrom-Json
        if ($req.cmd -eq 'ping') {
            $out = @{ status = 'ok'; pong = $true }
        } elseif ($req.cmd -eq 'find') {
            $out = Find-UIEl ([string]$req.name) ([string]$req.window_query) ([string]$req.ct_name) ([bool]$req.allow_edit)
        } elseif ($req.cmd -eq 'start_app') {
            $safe = ([string]$req.name).Trim()
            $apps = Get-StartApps | Where-Object { $_.Name -like "*$safe*" } |
                Sort-Object { if ($_.Name -ieq $safe) { 0 } else { 1 } } | Select-Object -First 1
            if ($apps) {
                Start-Process ("shell:AppsFolder\" + $apps.AppID)
                $out = @{ status = 'ok'; opened = [string]$apps.Name; method = 'start_apps_uwp' }
            } else {
                $out = @{ status = 'not_found'; name = $safe }
            }
        } else {
            $out = @{ status = 'error'; error = 'unknown_cmd' }
        }
    } catch {
        $out = @{ status = 'error'; error = [string]$_.Exception.Message }
    }
    [Console]::Out.WriteLine(($out | ConvertTo-Json -Compress -Depth 4))
    [Console]::Out.Flush()
}
"""


class PersistentUIAWorker:
    """Thread-safe persistent PowerShell UIA + Get-StartApps worker (zero flashing windows)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None

    def _ensure_started_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        try:
            self._proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WORKER_PS],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="ignore",
                bufsize=1,
                creationflags=_NO_WINDOW,
            )
            return True
        except Exception:
            self._proc = None
            return False

    def _kill_locked(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass
            self._proc = None

    def request(self, payload: dict[str, Any], timeout: float = 8.0) -> dict[str, Any]:
        with self._lock:
            for attempt in range(2):
                if not self._ensure_started_locked():
                    return {"status": "error", "error": "Failed to start UIA worker"}
                assert self._proc is not None and self._proc.stdin and self._proc.stdout
                try:
                    self._proc.stdin.write(json.dumps(payload) + "\n")
                    self._proc.stdin.flush()
                    # Read response line with simple timeout via helper thread
                    box: list[str] = []

                    def _read() -> None:
                        try:
                            if self._proc and self._proc.stdout:
                                box.append(self._proc.stdout.readline())
                        except Exception:
                            pass

                    t = threading.Thread(target=_read, daemon=True)
                    t.start()
                    t.join(timeout=timeout)
                    if not box or not box[0].strip():
                        self._kill_locked()
                        if attempt == 0:
                            continue
                        return {"status": "error", "error": "UIA worker timed out"}
                    return json.loads(box[0])
                except Exception as exc:
                    self._kill_locked()
                    if attempt == 1:
                        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        return {"status": "error", "error": "UIA worker failed"}

    def find_element(self, name: str, window_query: str = "", control_type: str = "any") -> dict[str, Any]:
        ct_map = {
            "button": "Button",
            "listitem": "ListItem",
            "menuitem": "MenuItem",
            "hyperlink": "Hyperlink",
            "link": "Hyperlink",
            "edit": "Edit",
            "tabitem": "TabItem",
            "text": "Text",
            "image": "Image",
        }
        ct_name = ct_map.get(control_type.strip().lower(), "")
        return self.request(
            {
                "cmd": "find",
                "name": name.strip(),
                "window_query": window_query.strip(),
                "ct_name": ct_name,
                "allow_edit": ct_name == "Edit",
            }
        )

    def launch_start_app(self, app_name: str) -> dict[str, Any] | None:
        res = self.request({"cmd": "start_app", "name": app_name.strip()})
        if res.get("status") == "ok":
            return res
        return None

    def warm_up(self) -> None:
        """Pre-load PowerShell + UIAutomationClient in the background on startup."""
        threading.Thread(target=lambda: self.request({"cmd": "ping"}, timeout=10.0), daemon=True).start()

    def close(self) -> None:
        with self._lock:
            self._kill_locked()
