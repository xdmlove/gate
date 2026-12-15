#!/usr/bin/env python3
"""China Telecom (CT) real-time Cloudflare preferred IP list generator.

Aggregates live monitored IPv4 endpoints from WeTest.vip, cf.090227.xyz/ct,
HostMonit (addressesapi.090227.xyz/CloudFlareYes), and ip.164746.xyz without
consuming any Cloudflare Worker quota, then writes public/ct_best.txt.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parent
WETEST_URL = "https://www.wetest.vip/api/cf2dns/get_cloudflare_ip?key=o1zrmHAF&type=v4"
CF090227_CT_URL = "https://cf.090227.xyz/ct"
HOSTMONIT_URL = "https://addressesapi.090227.xyz/CloudFlareYes"
SPEED_TOP_URL = "https://addressesapi.090227.xyz/ip.164746.xyz"

DYNAMIC_FALLBACKS = [
    ("cf.090227.xyz", 443, "新加坡-动态优选域-01"),
    ("cloudflare.182682.xyz", 443, "新加坡-WeTest优选域-02"),
]

ALLOWED_COLOS = {"SIN", "NRT", "KIX", "TPE"}
COLO_REGION_LABEL = {
    "SIN": "新加坡",
    "NRT": "日本",
    "KIX": "日本",
    "TPE": "台湾",
}

_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9.-]+$")


def _fetch_text(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ct-best-builder)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _clean_remark(text: str) -> str:
    return re.sub(r"[#$\r\n\s]+", "", text).strip() or "电信优选"


def _parse_host_port(raw: str) -> tuple[str, int] | None:
    text = raw.strip().split("#", 1)[0].strip()
    if not text:
        return None
    if ":" in text:
        host, port_s = text.rsplit(":", 1)
        if not port_s.isdigit():
            return None
        port = int(port_s)
    else:
        host, port = text, 443
    if not (_IPV4_RE.fullmatch(host) or _HOST_RE.fullmatch(host)):
        return None
    if not 1 <= port <= 65535:
        return None
    return host, port


def collect_wetest_ct(max_rtt_ms: float = 200.0) -> list[tuple[str, int, str]]:
    items: list[tuple[float, str, int, str]] = []
    try:
        data: dict[str, Any] = json.loads(_fetch_text(WETEST_URL))
        info = data.get("info") or {}
        for group in ("CN", "CT"):
            for entry in info.get(group) or []:
                ip = str(entry.get("ip") or "").strip()
                if not _IPV4_RE.fullmatch(ip):
                    continue
                try:
                    loss = float(entry.get("loss_rate", 100))
                    rtt = float(entry.get("rtt_avg", 9999))
                except (TypeError, ValueError):
                    continue
                if loss != 0 or rtt > max_rtt_ms:
                    continue
                colo = re.sub(r"[^A-Za-z0-9]", "", str(entry.get("colo") or group)).upper()
                if colo not in ALLOWED_COLOS:
                    continue
                region = COLO_REGION_LABEL[colo]
                remark = f"{region}-电信-{colo}-{int(round(rtt))}ms"
                items.append((rtt, ip, 443, remark))
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] WeTest API fetch failed: {exc}")
    items.sort(key=lambda x: x[0])
    return [(ip, port, remark) for _, ip, port, remark in items]


def collect_cf090227_ct() -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    try:
        txt = _fetch_text(CF090227_CT_URL)
        idx = 0
        for line in txt.splitlines():
            parsed = _parse_host_port(line)
            if not parsed:
                continue
            idx += 1
            host, port = parsed
            out.append((host, port, f"新加坡-电信优选-{idx:02d}"))
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] cf.090227.xyz/ct fetch failed: {exc}")
    return out


def collect_hostmonit_ct() -> list[tuple[str, int, str]]:
    ct_lines: list[tuple[str, int, str]] = []
    default_lines: list[tuple[str, int, str]] = []
    try:
        txt = _fetch_text(HOSTMONIT_URL)
        ct_idx = 0
        def_idx = 0
        for line in txt.splitlines():
            line = line.strip()
            if not line or "#" not in line:
                continue
            parsed = _parse_host_port(line)
            if not parsed:
                continue
            host, port = parsed
            remark_raw = line.split("#", 1)[1]
            upper = remark_raw.upper()
            if "CT" in upper or "电信" in remark_raw:
                ct_idx += 1
                ct_lines.append((host, port, f"新加坡-HostMonit-{ct_idx:02d}"))
            elif "DEFAULT" in upper:
                def_idx += 1
                default_lines.append((host, port, f"新加坡-HostMonit优选-{def_idx:02d}"))
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] HostMonit fetch failed: {exc}")
    return ct_lines if ct_lines else default_lines[:5]


def collect_speed_top() -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    try:
        txt = _fetch_text(SPEED_TOP_URL)
        for line in txt.splitlines():
            line = line.strip()
            if not line:
                continue
            parsed = _parse_host_port(line)
            if not parsed:
                continue
            host, port = parsed
            raw_remark = line.split("#", 1)[1] if "#" in line else "Top"
            remark = _clean_remark(f"新加坡-极速电信-{raw_remark}")
            out.append((host, port, remark))
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] ip.164746.xyz fetch failed: {exc}")
    return out


def build_ct_best_lines() -> list[str]:
    merged: list[tuple[str, int, str]] = []
    merged.extend(collect_wetest_ct())
    merged.extend(collect_cf090227_ct())
    merged.extend(collect_hostmonit_ct())
    merged.extend(collect_speed_top())
    merged.extend(DYNAMIC_FALLBACKS)

    seen_hosts: set[str] = set()
    lines: list[str] = []
    for host, port, remark in merged:
        if host in seen_hosts:
            continue
        seen_hosts.add(host)
        lines.append(f"{host}:{port}#{_clean_remark(remark)}")
    return lines


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def main() -> int:
    public_dir = Path(os.environ.get("PUBLIC_DIR", str(REPO_DIR / "public")))
    out_path = public_dir / "ct_best.txt"
    lines = build_ct_best_lines()
    if len(lines) < 10:
        print(f"[WARN] Only {len(lines)} China Telecom entries collected (expected >= 10)")
    atomic_write(out_path, "\n".join(lines) + ("\n" if lines else ""))
    print(f"Generated {out_path} with {len(lines)} China Telecom entries")
    return 0 if lines else 1


if __name__ == "__main__":
    raise SystemExit(main())
