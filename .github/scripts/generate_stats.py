#!/usr/bin/env python3
"""Generate adaptive light/dark GitHub stats SVG cards and update featured repos in README.md.

Uses only the Python standard library and fetches real data from the GitHub REST API.
Outputs are deterministic so CI commits occur only when metrics or repositories actually change.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[2]
ASSETS_DIR = ROOT / "assets"
README_PATH = ROOT / "README.md"

USER = os.environ.get("GITHUB_USER", "codolix").strip()
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
API_BASE = "https://api.github.com"

LANG_COLORS = {
    "TypeScript": "#3178C6",
    "JavaScript": "#F1E05A",
    "Python": "#3572A5",
    "Go": "#00ADD8",
    "Rust": "#DEA584",
    "Java": "#B07219",
    "Kotlin": "#A97BFF",
    "C": "#555555",
    "C++": "#F34B7D",
    "C#": "#178600",
    "Swift": "#F05138",
    "Ruby": "#701516",
    "PHP": "#4F5D95",
    "HTML": "#E34C26",
    "CSS": "#563D7C",
    "Shell": "#89E051",
    "Dockerfile": "#384D54",
    "Dart": "#00B4AB",
    "SQL": "#E38C00",
}

FALLBACK_PALETTE = ["#22D3EE", "#6366F1", "#38BDF8", "#10B981", "#F59E0B", "#EC4899"]

THEMES = {
    "dark": {
        "bg_start": "#0B1120",
        "bg_end": "#0D1117",
        "card_bg": "#111827",
        "card_border": "#1F2937",
        "border": "#30363D",
        "text_primary": "#F8FAFC",
        "text_secondary": "#94A3B8",
        "text_muted": "#64748B",
        "accent_a": "#22D3EE",
        "accent_b": "#818CF8",
        "track_bg": "#1E293B",
        "pill_bg": "#0F172A",
        "pill_border": "#1E3A5F",
        "pill_text": "#7DD3FC",
        "metric_colors": ["#38BDF8", "#FBBF24", "#A78BFA", "#34D399"],
    },
    "light": {
        "bg_start": "#FFFFFF",
        "bg_end": "#F8FAFC",
        "card_bg": "#FFFFFF",
        "card_border": "#E2E8F0",
        "border": "#CBD5E1",
        "text_primary": "#0F172A",
        "text_secondary": "#475569",
        "text_muted": "#64748B",
        "accent_a": "#0284C7",
        "accent_b": "#4F46E5",
        "track_bg": "#E2E8F0",
        "pill_bg": "#F0F9FF",
        "pill_border": "#BAE6FD",
        "pill_text": "#0369A1",
        "metric_colors": ["#0284C7", "#D97706", "#4F46E5", "#059669"],
    },
}


def api_get(path: str) -> Any:
    url = path if path.startswith("https://") else f"{API_BASE}{path}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "codolix-profile-stats-generator",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_repos(username: str) -> list[dict[str, Any]]:
    repos: list[dict[str, Any]] = []
    page = 1
    while page <= 10:
        batch = api_get(f"/users/{username}/repos?type=owner&sort=updated&per_page=100&page={page}")
        if not isinstance(batch, list) or not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return repos


def format_number(value: int) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M".replace(".0M", "M")
    if value >= 10_000:
        return f"{value / 1_000:.1f}k".replace(".0k", "k")
    return f"{value:,}"


def format_joined(iso_date: str) -> str:
    try:
        parsed = dt.datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
        return parsed.strftime("%b %Y")
    except ValueError:
        return "Recently"


def compute_languages(username: str, owned_repos: list[dict[str, Any]]) -> list[tuple[str, float, str]]:
    totals: dict[str, int] = {}
    code_repos = [
        r for r in owned_repos
        if not r.get("fork") and not r.get("archived") and r.get("name", "").lower() != username.lower()
    ]
    # Fetch exact language byte totals for the top 20 most recently pushed/starred repos.
    code_repos.sort(key=lambda r: (r.get("stargazers_count", 0), r.get("pushed_at", "")), reverse=True)
    for repo in code_repos[:20]:
        repo_name = repo.get("name")
        if not repo_name:
            continue
        try:
            lang_map = api_get(f"/repos/{username}/{repo_name}/languages")
            if isinstance(lang_map, dict):
                for lang, count in lang_map.items():
                    if isinstance(count, int) and count > 0:
                        totals[lang] = totals.get(lang, 0) + count
        except urllib.error.HTTPError:
            primary = repo.get("language")
            if primary:
                totals[primary] = totals.get(primary, 0) + 1

    grand_total = sum(totals.values())
    if grand_total <= 0:
        return []

    ordered = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    top = ordered[:5]
    remainder = sum(v for _, v in ordered[5:])
    if remainder > 0:
        top.append(("Other", remainder))

    result: list[tuple[str, float, str]] = []
    for idx, (lang, amount) in enumerate(top):
        pct = (amount / grand_total) * 100.0
        color = LANG_COLORS.get(lang, FALLBACK_PALETTE[idx % len(FALLBACK_PALETTE)])
        result.append((lang, pct, color))
    return result


def render_stats_svg(
    theme_name: str,
    username: str,
    public_repos: int,
    total_stars: int,
    followers: int,
    total_forks: int,
    public_gists: int,
    joined_label: str,
    languages: list[tuple[str, float, str]],
) -> str:
    t = THEMES[theme_name]
    safe_user = html.escape(username)
    safe_joined = html.escape(joined_label)

    metrics = [
        ("PUBLIC REPOS", format_number(public_repos), f"{public_gists} public gist{'s' if public_gists != 1 else ''}"),
        ("TOTAL STARS", format_number(total_stars), "Across original repos"),
        ("FOLLOWERS", format_number(followers), "GitHub community"),
        ("TOTAL FORKS", format_number(total_forks), "Open-source reuse"),
    ]

    cards_svg: list[str] = []
    card_w = 264
    gap = 20
    start_x = 42
    for idx, (label, value, sub) in enumerate(metrics):
        x = start_x + idx * (card_w + gap)
        accent = t["metric_colors"][idx]
        cards_svg.append(
            f"""
    <g transform="translate({x}, 82)">
      <rect width="{card_w}" height="106" rx="12" fill="{t['card_bg']}" stroke="{t['card_border']}" stroke-width="1.2"/>
      <rect x="0" y="18" width="3.5" height="32" rx="1.75" fill="{accent}"/>
      <text x="20" y="34" class="mono" font-size="11.5" font-weight="600" letter-spacing="1.1" fill="{t['text_muted']}">{html.escape(label)}</text>
      <text x="20" y="72" class="sans" font-size="36" font-weight="800" fill="{t['text_primary']}">{html.escape(value)}</text>
      <text x="20" y="93" class="sans" font-size="12.5" fill="{t['text_secondary']}">{html.escape(sub)}</text>
    </g>"""
        )

    bar_x = 42
    bar_w = 1116
    bar_y = 228
    bar_h = 12
    if languages:
        segments: list[str] = []
        legend_items: list[str] = []
        cursor_x = 0.0
        for idx, (lang, pct, color) in enumerate(languages):
            seg_w = max(4.0, (pct / 100.0) * bar_w)
            if idx == len(languages) - 1:
                seg_w = max(0.0, bar_w - cursor_x)
            segments.append(
                f'<rect x="{bar_x + cursor_x:.1f}" y="{bar_y}" width="{seg_w:.1f}" height="{bar_h}" fill="{color}"/>'
            )
            cursor_x += seg_w

            lx = bar_x + idx * 188
            legend_items.append(
                f'<g transform="translate({lx}, 260)">'
                f'<circle cx="5" cy="-4" r="4.5" fill="{color}"/>'
                f'<text x="16" y="0" class="sans" font-size="12.5" font-weight="600" fill="{t["text_primary"]}">{html.escape(lang)}</text>'
                f'<text x="152" y="0" text-anchor="end" class="mono" font-size="12" fill="{t["text_muted"]}">{pct:.1f}%</text>'
                f'</g>'
            )

        lang_section = f"""
    <text x="{bar_x}" y="216" class="mono" font-size="11.5" font-weight="600" letter-spacing="1.1" fill="{t['text_muted']}">LANGUAGE DISTRIBUTION</text>
    <clipPath id="lang-bar-clip-{theme_name}">
      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="6"/>
    </clipPath>
    <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="6" fill="{t['track_bg']}"/>
    <g clip-path="url(#lang-bar-clip-{theme_name})">
      {''.join(segments)}
    </g>
    {''.join(legend_items)}"""
    else:
        lang_section = f"""
    <text x="{bar_x}" y="216" class="mono" font-size="11.5" font-weight="600" letter-spacing="1.1" fill="{t['text_muted']}">LANGUAGE DISTRIBUTION</text>
    <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="6" fill="{t['track_bg']}"/>
    <rect x="{bar_x}" y="{bar_y}" width="180" height="{bar_h}" rx="6" fill="url(#stats-accent-{theme_name})" opacity="0.65"/>
    <text x="{bar_x}" y="261" class="sans" font-size="13" fill="{t['text_secondary']}">Fresh profile launched · Language breakdown populates automatically as code repositories are published.</text>"""

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="286" viewBox="0 0 1200 286" role="img" aria-labelledby="stats-title-{theme_name}">
  <title id="stats-title-{theme_name}">GitHub Snapshot for {safe_user}</title>
  <defs>
    <linearGradient id="stats-bg-{theme_name}" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{t['bg_start']}"/>
      <stop offset="100%" stop-color="{t['bg_end']}"/>
    </linearGradient>
    <linearGradient id="stats-accent-{theme_name}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t['accent_a']}"/>
      <stop offset="100%" stop-color="{t['accent_b']}"/>
    </linearGradient>
    <style>
      .mono {{ font-family: ui-monospace, 'SFMono-Regular', Menlo, Monaco, Consolas, 'Liberation Mono', monospace; }}
      .sans {{ font-family: 'Inter', 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif; }}
    </style>
  </defs>

  <rect x="1" y="1" width="1198" height="284" rx="16" fill="url(#stats-bg-{theme_name})" stroke="{t['border']}" stroke-width="1.3"/>
  <rect x="42" y="1" width="1116" height="2.5" rx="1.25" fill="url(#stats-accent-{theme_name})" opacity="0.8"/>

  <!-- Header -->
  <text x="42" y="47" class="sans" font-size="21" font-weight="700" fill="{t['text_primary']}">GitHub Snapshot</text>
  <text x="228" y="47" class="mono" font-size="13.5" fill="{t['text_muted']}">@{safe_user}</text>
  <g transform="translate(966, 26)">
    <rect width="192" height="30" rx="15" fill="{t['pill_bg']}" stroke="{t['pill_border']}" stroke-width="1.1"/>
    <text x="96" y="19.5" text-anchor="middle" class="mono" font-size="12" font-weight="600" fill="{t['pill_text']}">MEMBER SINCE {safe_joined.upper()}</text>
  </g>

  {''.join(cards_svg)}
  {lang_section}
</svg>
"""


def build_repos_markdown(username: str, owned_repos: list[dict[str, Any]]) -> str:
    candidates = [
        r for r in owned_repos
        if not r.get("fork")
        and not r.get("archived")
        and not r.get("private")
        and r.get("name", "").lower() != username.lower()
    ]
    candidates.sort(
        key=lambda r: (r.get("stargazers_count", 0), r.get("forks_count", 0), r.get("pushed_at", "")),
        reverse=True,
    )
    featured = candidates[:6]

    if not featured:
        return (
            "| Repository | Focus | Links |\n"
            "| :--- | :--- | :--- |\n"
            f"| **[`{username}/{username}`](https://github.com/{username}/{username})** "
            "| Adaptive GitHub profile README, SVG branding system, and automated GitHub Actions stats pipeline. "
            f"| [Source](https://github.com/{username}/{username}) |\n\n"
            "> New open-source projects are on the way. **Follow "
            f"[@{username}](https://github.com/{username})** to see upcoming releases — this table updates automatically as repositories go live."
        )

    lines = [
        "| Repository | Description | Language | Stars | Forks |",
        "| :--- | :--- | :--- | :---: | :---: |",
    ]
    for repo in featured:
        name = repo.get("name", "")
        url = repo.get("html_url") or f"https://github.com/{username}/{name}"
        raw_desc = (repo.get("description") or "Open-source project by " + username).strip()
        desc = html.escape(raw_desc).replace("|", "\\|")
        lang = html.escape(repo.get("language") or "—")
        stars = int(repo.get("stargazers_count", 0))
        forks = int(repo.get("forks_count", 0))
        lines.append(
            f"| **[`{html.escape(name)}`]({html.escape(url)})** | {desc} | `{lang}` | `{stars}` | `{forks}` |"
        )
    return "\n".join(lines)


def update_readme_repos_section(repos_md: str) -> None:
    if not README_PATH.exists():
        return
    content = README_PATH.read_text(encoding="utf-8")
    pattern = re.compile(r"(<!-- REPOS:START -->)(.*?)(<!-- REPOS:END -->)", re.DOTALL)
    if not pattern.search(content):
        return
    replacement = f"\\1\n{repos_md}\n\\3"
    updated = pattern.sub(replacement, content, count=1)
    if updated != content:
        README_PATH.write_text(updated, encoding="utf-8")


def main() -> int:
    try:
        profile = api_get(f"/users/{USER}")
        repos = fetch_repos(USER)
    except urllib.error.URLError as exc:
        print(f"Error querying GitHub API for {USER}: {exc}", file=sys.stderr)
        return 1

    owned_non_forks = [r for r in repos if not r.get("fork")]
    public_repos = int(profile.get("public_repos", len(repos)))
    followers = int(profile.get("followers", 0))
    public_gists = int(profile.get("public_gists", 0))
    total_stars = sum(int(r.get("stargazers_count", 0)) for r in owned_non_forks)
    total_forks = sum(int(r.get("forks_count", 0)) for r in owned_non_forks)
    joined_label = format_joined(str(profile.get("created_at", "")))
    languages = compute_languages(USER, repos)

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    for theme_name in ("dark", "light"):
        svg = render_stats_svg(
            theme_name=theme_name,
            username=USER,
            public_repos=public_repos,
            total_stars=total_stars,
            followers=followers,
            total_forks=total_forks,
            public_gists=public_gists,
            joined_label=joined_label,
            languages=languages,
        )
        out_path = ASSETS_DIR / f"stats-{theme_name}.svg"
        if not out_path.exists() or out_path.read_text(encoding="utf-8") != svg:
            out_path.write_text(svg, encoding="utf-8")

    repos_md = build_repos_markdown(USER, repos)
    update_readme_repos_section(repos_md)
    print(
        f"Updated stats for {USER}: repos={public_repos}, stars={total_stars}, "
        f"followers={followers}, forks={total_forks}, langs={len(languages)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
