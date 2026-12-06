"""The numbers the team reviews in meetings: what's working, what you keep fixing by hand, what's stuck."""
from __future__ import annotations

import difflib
import json
from collections import Counter
from pathlib import Path

from builder.build import lead_key, list_builds
from scanner.chains import drop_franchises

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
NO_SITE = ("no_site", "social_only", "ordering_only", "directory_site", "down", "parked")


def _scan_dirs() -> list[Path]:
    return [d for d in REPORTS.iterdir() if (d / "leads.json").exists()] if REPORTS.exists() else []


def gather() -> dict:
    m = {"scans": 0, "leads": Counter(), "franchises_skipped": 0, "site_status": Counter(),
         "builds": {"count": 0, "before": [], "after": [], "layouts": Counter(), "palette_from": Counter(),
                    "still_weak": Counter(), "todo": Counter()},
         "emails": {"count": 0, "status": Counter(), "how": Counter(), "edited": 0, "edit_share": [],
                    "edit_examples": [], "missing_to": 0, "sent": Counter(), "answered": Counter(), "reply_kinds": Counter(),
                    "words_replied": [], "words_quiet": [], "bounced": 0},
         "your_fixes": {"layout_overrides": Counter(), "links_pasted": 0, "skipped_leads": 0},
         "outcomes": Counter()}
    for d in _scan_dirs():
        try:
            data = json.loads((d / "leads.json").read_text())
        except (json.JSONDecodeError, OSError):
            continue
        m["scans"] += 1
        kept = drop_franchises(data)
        m["franchises_skipped"] += len(data.get("results", [])) - len(kept.get("results", [])) + len((data.get("meta") or {}).get("chains_skipped") or [])
        for a in kept.get("results", []):
            m["leads"]["total"] += 1
            m["site_status"][a.get("site_status", "?")] += 1
            if a.get("site_status") in NO_SITE:
                m["leads"]["no_site"] += 1
            if a.get("opportunity", 0) >= 60:
                m["leads"]["strong"] += 1
        st = json.loads((d / "status.json").read_text()) if (d / "status.json").exists() else {}
        for k, v in st.items():
            if v.get("layout"):
                m["your_fixes"]["layout_overrides"][v["layout"]] += 1
            m["your_fixes"]["links_pasted"] += len(v.get("links") or [])
            if v.get("status") == "skip":
                m["your_fixes"]["skipped_leads"] += 1
        for k, b in list_builds(d.name).items():
            bm = m["builds"]
            bm["count"] += 1
            if b["old"].get("status") in ("has_site", "directory_site"):
                bm["before"].append(b["old"].get("score", 0))
            bm["after"].append(b["new"]["score"])
            bm["layouts"][b.get("layout", "bold")] += 1
            bm["palette_from"][(b.get("theme") or {}).get("palette_from", "cuisine palette")] += 1
            for c in b["new"].get("checks", []):
                if c["status"] in ("fail", "warn") and c["num"] not in (7, 8, 18):  # those happen at launch
                    bm["still_weak"][c["title"]] += 1
            for t in b.get("todo", []):
                bm["todo"][t.split(":")[0]] += 1
            e = b.get("email")
            if e:
                em = m["emails"]
                em["count"] += 1
                em["status"][e.get("status", "draft")] += 1
                em["how"][e.get("how", "template")] += 1
                if not e.get("to"):
                    em["missing_to"] += 1
                # what gets answers: the team learns from this in meetings
                if e.get("status", "draft") != "draft" or e.get("sent_msg"):
                    how = e.get("how", "template")
                    words = len((e.get("body") or "").split("\n\n[")[0].split())
                    real = [r for r in e.get("replies") or [] if r.get("kind") != "auto_reply"]
                    em["sent"][how] += 1
                    em["bounced"] += bool(e.get("bounced"))
                    if real:
                        em["answered"][how] += 1
                        em["words_replied"].append(words)
                        for r in real:
                            em["reply_kinds"][r.get("kind", "other")] += 1
                    else:
                        em["words_quiet"].append(words)
                first = (e.get("first_draft") or {}).get("body", "")
                if first and e.get("body") and first != e["body"]:
                    em["edited"] += 1
                    ratio = difflib.SequenceMatcher(None, first, e["body"]).ratio()
                    em["edit_share"].append(round(1 - ratio, 2))
                    if len(em["edit_examples"]) < 3:
                        diff = [ln for ln in difflib.unified_diff(first.splitlines(), e["body"].splitlines(), lineterm="", n=0)
                                if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]
                        em["edit_examples"].append({"restaurant": b["name"], "diff": diff[:12]})
                if e.get("status") in ("replied", "meeting", "won", "not_interested"):
                    m["outcomes"][e["status"]] += 1
                if (e.get("meeting") or {}).get("outcome"):
                    m["outcomes"]["meetings_held"] += 1
    bm = m["builds"]
    avg = lambda xs: round(sum(xs) / len(xs)) if xs else None
    out = {
        "scans": m["scans"], "leads": dict(m["leads"]) | {"total": m["leads"]["total"]},
        "franchises_skipped": m["franchises_skipped"], "site_status": dict(m["site_status"]),
        "builds": {"count": bm["count"], "avg_before": avg(bm["before"]), "avg_after": avg(bm["after"]),
                   "layouts": dict(bm["layouts"]), "palette_from": dict(bm["palette_from"]),
                   "checks_new_sites_still_miss": bm["still_weak"].most_common(5),
                   "owner_info_still_needed": bm["todo"].most_common(5)},
        "emails": {"count": m["emails"]["count"], "status": dict(m["emails"]["status"]), "written_by": dict(m["emails"]["how"]),
                   "you_edited": m["emails"]["edited"], "avg_share_changed": avg([x * 100 for x in m["emails"]["edit_share"]]),
                   "edit_examples": m["emails"]["edit_examples"], "no_address_found": m["emails"]["missing_to"],
                   "replies": {"sent_by_writer": dict(m["emails"]["sent"]), "answered_by_writer": dict(m["emails"]["answered"]),
                               "reply_rate": round(100 * sum(m["emails"]["answered"].values()) / max(1, sum(m["emails"]["sent"].values()))),
                               "kinds": dict(m["emails"]["reply_kinds"]), "bounced": m["emails"]["bounced"],
                               "avg_words_answered": avg(m["emails"]["words_replied"]), "avg_words_unanswered": avg(m["emails"]["words_quiet"])}},
        "your_fixes": {"layout_overrides": dict(m["your_fixes"]["layout_overrides"]),
                       "links_pasted": m["your_fixes"]["links_pasted"], "skipped_leads": m["your_fixes"]["skipped_leads"]},
        "outcomes": dict(m["outcomes"]),
    }
    out["leads"].setdefault("total", 0)
    return out
