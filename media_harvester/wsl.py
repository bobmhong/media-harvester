"""Read Windows directory metadata under WSL, where Linux stat omits recall flags."""

import os
import platform
import re
import subprocess
from pathlib import Path

from .platforms import REMOTE_FLAGS


def windows_mount(path):
    return bool(
        re.match(r"^/mnt/[a-z]/", str(path) + "/")
        and (os.environ.get("WSL_DISTRO_NAME") or "microsoft" in platform.release().lower())
    )


def convert(path, mode):
    proc = subprocess.run(
        ["wslpath", mode, str(path)], check=False, capture_output=True, encoding="utf-8"
    )
    if proc.returncode:
        raise OSError("Unable to convert path with wslpath")
    return proc.stdout.rstrip("\r\n")


def pictures():
    folders = list(lines("[Console]::WriteLine([Environment]::GetFolderPath('MyPictures'))"))
    if len(folders) != 1 or not folders[0]:
        raise ValueError("Cannot locate Windows Pictures folder")
    return Path(convert(folders[0], "-u"))


def lines(script, data=""):
    # Paths are input data, never interpolated into PowerShell source.
    preamble = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
"""
    with subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", preamble + script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    ) as proc:
        proc.stdin.write(data + "\n")
        proc.stdin.close()
        for line in proc.stdout:
            yield line.rstrip("\r\n")
        if proc.wait():
            raise OSError(
                "Cannot read Windows sync flags. Check WSL interoperability or run with Windows Python."
            )


def local(path):
    script = """
$p = [Console]::ReadLine()
[Console]::WriteLine([int][IO.File]::GetAttributes($p))
"""
    flags = list(lines(script, convert(path, "-w")))
    return len(flags) == 1 and not (int(flags[0]) & REMOTE_FLAGS)


# Read cached directory entries, never file streams. Do not descend into junctions.
ENUMERATE = r"""
$root = [Console]::ReadLine().TrimEnd('\') + '\'
$limit = [int][Console]::ReadLine()
$pending = New-Object 'System.Collections.Generic.Stack[string]'
$pending.Push($root)
$count = 0
while ($pending.Count -gt 0) {
    $dir = New-Object IO.DirectoryInfo($pending.Pop())
    foreach ($item in $dir.EnumerateFileSystemInfos()) {
        if ($item.Name.StartsWith('.')) { continue }
        $attr = [int]$item.Attributes
        if ($attr -band 16) {
            if ($item.Name.EndsWith('.photoslibrary', [StringComparison]::OrdinalIgnoreCase)) { continue }
            if ($attr -band 1024) {
                if ((Get-Item -LiteralPath $item.FullName -Force).LinkType -in @('Junction','SymbolicLink')) { continue }
                if ($attr -band 0x441000) { throw 'Cloud subdirectory is not fully local' }
            }
            $pending.Push($item.FullName)
        } else {
            $relative = $item.FullName.Substring($root.Length)
            [Console]::WriteLine(("{0}`t{1}`t{2}`t{3}" -f $attr,$item.Length,$item.LastWriteTimeUtc.Ticks,$relative))
            $count++
            if ($limit -gt 0 -and $count -ge $limit) { exit 0 }
        }
    }
}
"""


def entries(root, limit=0):
    for line in lines(ENUMERATE, f"{convert(root, '-w')}\n{limit}"):
        flags, size, ticks, name = line.split("\t", 3)
        path = root / name.replace("\\", "/")
        if not path.is_relative_to(root) or ".." in path.parts:
            raise ValueError("Invalid Windows path")
        yield path, bool(int(flags) & REMOTE_FLAGS), int(size), (int(ticks) - 621355968000000000) * 100
