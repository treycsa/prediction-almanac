#!/usr/bin/env python3
"""Generate the MkDocs site (build order step 6) from data/*.yaml.

The README is one long page of tables, so the per-platform `data:` block (API, live
order book, history, free archive, known gaps) no longer fits in it. This script writes
one page per platform and per source, plus section pages for tools and exclusions, into
`site_src/` (generated, never committed). `mkdocs build` turns that into the site.

It reuses build.py's loaders, validation and display helpers, so the README, the JSON
export and the site can never disagree about grouping, volume or who may trade.

    python scripts/site.py            # write site_src/
    python scripts/site.py --check    # also fail on any internal link that points nowhere
"""

import argparse
import datetime as dt
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402  (sibling module, same data rules)

ROOT = B.ROOT
OUT = ROOT / "site_src"

HISTORICAL = {"none": "None", "partial": "Partial", "full": "Full"}
RECORDER = {"yes": "Yes", "planned": "Planned", "no": "No"}


def yes_no(value):
    if value is None:
        return "unknown"
    return "yes" if value else "no"


def repo_slug(config):
    # A fork publishes its own site; the config's repo names the upstream.
    return os.environ.get("GITHUB_REPOSITORY") or config["site"]["repo"]


def edit_link(config, entry):
    return f"https://github.com/{repo_slug(config)}/edit/main/{entry['_file']}"


def link(name, url):
    return f"[{B.md(name)}]({url})"


def countries(codes):
    return ", ".join(f"{B.flags([c])} {B.country_name(c)}" for c in sorted(codes, key=B.country_name))


# ---- pages -----------------------------------------------------------------

def platform_page(p, config, source_slugs, tools_by_platform, sources_by_platform):
    lines = [f"# {p['name']}", "", B.md(p.get("description")) if p.get("description") else "", ""]
    facts = [
        ("Website", link(p["url"], p["url"])),
        ("Type", B.ptype(p)),
        ("Status", p.get("status")),
        ("Launched", p.get("launched")),
    ]
    v = B.vol(p)
    if v != "-":
        m = p.get("metrics") or {}
        facts.append(("Volume", f"{v} ({B.md(m.get('source'))}, as of {m.get('as_of')})"))
    if p.get("aliases"):
        facts.append(("Also known as", ", ".join(p["aliases"])))
    lines += ["| | |", "|---|---|"] + [f"| {k} | {B.md(val)} |" for k, val in facts if val not in (None, "")]

    geo = p.get("geo")
    if geo:
        parts = B.geo_parts(p, config)
        lines += ["", "## Who can trade", "", parts["text"] if parts else "-", ""]
        if geo.get("restricted"):
            lines += [f"**Cannot trade ({len(geo['restricted'])}):** {countries(geo['restricted'])}", ""]
        if geo.get("allowed"):
            lines += [f"**Can trade ({len(geo['allowed'])}):** {countries(geo['allowed'])}", ""]
        if geo.get("notes"):
            lines += [B.md(geo["notes"]), ""]
        if geo.get("source"):
            as_of = f", checked {geo['as_of']}" if geo.get("as_of") else ""
            lines += [f"Source: {link('terms', geo['source'])}{as_of}.", ""]

    data = p.get("data")
    if data:
        archive = data.get("free_archive")
        if archive and archive in source_slugs:
            archive = f"[{source_slugs[archive]}](../sources/{archive}.md)"
        rows = [
            ("Public API", yes_no(data.get("public_api"))),
            ("Live order book", yes_no(data.get("live_orderbook"))),
            ("Historical data", HISTORICAL.get(data.get("historical"), "unknown")),
            ("Granularity", data.get("granularity")),
            ("Free archive", archive),
            ("Recorder support", RECORDER.get(data.get("recorder_support"), "unknown")),
        ]
        lines += ["## Data you can get", "", "| | |", "|---|---|"]
        lines += [f"| {k} | {v if k == 'Free archive' and v else B.md(v)} |" for k, v in rows]
        if data.get("known_gaps"):
            lines += ["", f"**Known gaps:** {B.md(data['known_gaps'])}"]
        lines.append("")

    srcs = sorted(sources_by_platform.get(p["slug"], []), key=lambda s: s["name"].lower())
    if srcs:
        lines += ["## Datasets and feeds", ""]
        lines += [f"- [{B.md(s['name'])}](../sources/{s['slug']}.md) - {B.md(s.get('description'))}" for s in srcs]
        lines.append("")
    tls = sorted(tools_by_platform.get(p["slug"], []), key=lambda t: t["name"].lower())
    if tls:
        lines += ["## Tools", ""]
        lines += [f"- {link(t['name'], t['url'])} - {B.md(t.get('description'))}" for t in tls]
        lines.append("")
    if p.get("tags"):
        lines += ["Tags: " + ", ".join(f"`{t}`" for t in p["tags"]), ""]
    lines += [f"[Edit this entry]({edit_link(config, p)})", ""]
    return "\n".join(lines)


def source_page(s, config, platform_names):
    lines = [f"# {s['name']}", "", B.md(s.get("description")) if s.get("description") else "", ""]
    cov = s.get("coverage") or {}
    covers = [
        f"[{platform_names[x]}](../platforms/{x}.md)" if x in platform_names else B.md(x)
        for x in (s.get("platforms") or [])
    ]
    rows = [
        ("Link", link(s["url"], s["url"])),
        ("Kind", s.get("kind")),
        ("Covers", ", ".join(covers) or None),
        ("Prices", s.get("prices")),
        ("Format", s.get("format")),
        ("Granularity", s.get("granularity")),
        ("Range", cov.get("range")),
        ("Completeness", cov.get("completeness")),
        ("Access", s.get("access")),
        ("Price", s.get("price")),
        ("Free sample", s.get("sample")),
    ]
    raw = {"Link", "Covers"}
    lines += ["| | |", "|---|---|"]
    lines += [f"| {k} | {v if k in raw else B.md(v)} |" for k, v in rows if v not in (None, "")]
    if cov.get("known_gaps"):
        lines += ["", f"**Known gaps:** {B.md(cov['known_gaps'])}"]
    lines.append("")
    if s.get("tags"):
        lines += ["Tags: " + ", ".join(f"`{t}`" for t in s["tags"]), ""]
    lines += [f"[Edit this entry]({edit_link(config, s)})", ""]
    return "\n".join(lines)


def platforms_index(config, live):
    lines = ["# Platforms", ""]
    for g in B.group_platforms(live, config):
        lines += [f"## {g['title']}", ""]
        if g.get("note"):
            lines += [B.md(g["note"]), ""]
        head = "| Platform | Type | Volume | Who can trade |" if g["show_volume"] else "| Platform | Type | Who can trade |"
        lines += [head, "|---|---|---|---|" if g["show_volume"] else "|---|---|---|"]
        for p in g["platforms"]:
            geo = B.geo_parts(p, config)
            cells = [f"[{B.md(p['name'])}]({p['slug']}.md)", B.md(B.ptype(p))]
            if g["show_volume"]:
                cells.append(B.vol(p))
            cells.append(B.md(geo["text"]) if geo else "-")
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines)


def sources_index(sources):
    lines = ["# Data sources", ""]
    for kind, title in (("dataset", "Datasets"), ("odds-feed", "Odds feeds")):
        members = sorted((s for s in sources if s["kind"] == kind), key=lambda s: s["name"].lower())
        if not members:
            continue
        lines += [f"## {title}", "", "| Source | Covers | Access | |", "|---|---|---|---|"]
        for s in members:
            lines.append(
                f"| [{B.md(s['name'])}]({s['slug']}.md) | {B.md(', '.join(s.get('platforms') or []))} "
                f"| {B.md(s.get('access'))} | {B.md(s.get('description'))} |"
            )
        lines.append("")
    return "\n".join(lines)


def tools_page(config, tools, sources):
    lines = ["# Tools", ""]
    for g in B.group_tools(tools, config):
        lines += [f"## {g['title']}", ""]
        if g.get("note"):
            lines += [B.md(g["note"]), ""]
        lines += [f"| {g['item_label']} | Covers | Status | |", "|---|---|---|---|"]
        for t in g["tools"]:
            covers = ", ".join(t.get("platforms") or []) or g.get("covers_default") or ""
            lines.append(f"| {B.tool_name(t)} | {B.md(covers)} | {B.status(t)} | {B.md(t.get('description'))} |")
        lines.append("")
    rows = B.paid_rows(tools, sources, config)
    if rows:
        lines += [f"## {config['paid_section']['title']}", "", B.md(config["paid_section"].get("note")), ""]
        lines += ["| Name | What | Price | |", "|---|---|---|---|"]
        lines += [f"| {link(r['name'], r['url'])} | {B.md(r['what'])} | {B.md(r['price'])} | {B.md(r['description'])} |" for r in rows]
        lines.append("")
    return "\n".join(lines)


def excluded_page(excluded):
    lines = ["# Considered and left out", "", "Each of these was looked at and rejected, with the reason.", ""]
    lines += ["| Name | Why not |", "|---|---|"]
    for e in excluded:
        name = link(e.get("name") or e.get("url"), e["url"]) if e.get("url") else B.md(e.get("name"))
        lines.append(f"| {name} | {B.md(e.get('reason'))} |")
    lines.append("")
    return "\n".join(lines)


def home_page(config, live, sources, tools, today):
    s = config["site"]
    return "\n".join([
        f"# {s['title']}", "", B.md(s.get("tagline")), "",
        f"**{len(live)} platforms, {len(sources)} data sources, {len(tools)} tools.** "
        f"Edition of {today}, rebuilt from the data every day.", "",
        "- [Platforms](platforms/index.md): one page each, with the data you can get out of it",
        "- [Data sources](sources/index.md): datasets and odds feeds you can backtest on",
        "- [Tools](tools.md): bots, scanners, dashboards, research",
        "- [Left out](excluded.md): what was considered and why it is not listed", "",
        f"The data is CC0 and lives in [the repo](https://github.com/{repo_slug(config)}/tree/main/data). "
        "Every page has an edit link.", "",
    ])


# ---- checks ----------------------------------------------------------------

LINK_RE = re.compile(r"\]\(([^)\s]+\.md)\)")


def broken_links(out):
    bad = []
    for page in out.rglob("*.md"):
        for target in LINK_RE.findall(page.read_text(encoding="utf-8")):
            if not (page.parent / target).resolve().exists():
                bad.append(f"{page.relative_to(out)} -> {target}")
    return bad


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail on internal links that point nowhere")
    args = parser.parse_args()

    config = B.load_yaml(ROOT / "config.yml")
    platforms, tools, sources = (B.load_entries(k) for k in ("platforms", "tools", "sources"))
    excluded = B.load_yaml(ROOT / "data" / "excluded.yml") or []
    errors = []
    for kind, entries in (("platforms", platforms), ("tools", tools), ("sources", sources)):
        errors += B.validate(kind, entries)
    errors += B.cross_check(platforms, tools, sources)
    if errors:
        B.fail(errors)

    live = [p for p in platforms if p["status"] not in ("dead", "deprecated")]
    platform_names = {p["slug"]: p["name"] for p in live}
    source_slugs = {s["slug"]: s["name"] for s in sources}
    tools_by_platform, sources_by_platform = {}, {}
    for t in tools:
        for x in t.get("platforms") or []:
            tools_by_platform.setdefault(x, []).append(t)
    for s in sources:
        for x in s.get("platforms") or []:
            sources_by_platform.setdefault(x, []).append(s)

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "platforms").mkdir(parents=True)
    (OUT / "sources").mkdir()
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")

    def write(rel, text):
        (OUT / rel).write_text(text, encoding="utf-8")

    write("index.md", home_page(config, live, sources, tools, today))
    write("platforms/index.md", platforms_index(config, live))
    for p in live:
        write(f"platforms/{p['slug']}.md", platform_page(p, config, source_slugs, tools_by_platform, sources_by_platform))
    write("sources/index.md", sources_index(sources))
    for s in sources:
        write(f"sources/{s['slug']}.md", source_page(s, config, platform_names))
    write("tools.md", tools_page(config, tools, sources))
    write("excluded.md", excluded_page(excluded))
    preview = ROOT / "docs" / "preview.png"
    if preview.exists():
        shutil.copy2(preview, OUT / "preview.png")

    if args.check:
        bad = broken_links(OUT)
        if bad:
            B.fail([f"broken link: {b}" for b in bad])
    print(f"Wrote site_src/: {len(live)} platform pages, {len(sources)} source pages, tools, excluded.")


if __name__ == "__main__":
    main()
