"""Bot 3: draft an outreach email for each built site, tailored to that restaurant.

Uses what the scan and the build learned about them: what they serve, what guests praise in their reviews,
their story, how the place feels (layout, colors), what was wrong with their web presence and what the new
site fixes. Claude writes the email when Anthropic credentials are set up (playbook.md is its brief);
otherwise a built-in template does, so drafting always works. Never sends anything: you review and send.

Saved as reports/<scan>/sites/<slug>/email.json. Your edits are kept next to the first draft, so a later
"improver" can learn from how you change them."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
PLAYBOOK = ROOT / "playbook.md"
MODEL = "claude-opus-5-5"

# How each kind of place should sound, picked from the site's layout (which already reflects the kind of place).
VOICE = {
    "editorial": "polished and understated, like a note to a chef who cares about craft; no exclamation marks",
    "cozy": "warm and friendly, like a neighbor who loves their pastries or coffee",
    "bold": "upbeat, direct and confident; short punchy sentences",
    "market": "casual, practical and quick; focus on ordering, hours and getting found",
}
STATUS_PHRASE = {
    "no_site": "they have no website, so searchers only see a map listing",
    "social_only": "their only 'website' is a social media page",
    "ordering_only": "their only 'website' is an ordering or booking platform page they don't own",
    "directory_site": "the only page search shows for them is a directory site's page they don't run",
    "down": "their website wasn't loading",
    "parked": "their web address shows a parked domain page",
    "has_site": "they have a site, with real problems",
}
PROFILE_KEYS = {"name": "SCOUT_FROM_NAME", "business": "SCOUT_FROM_BUSINESS", "email": "SCOUT_FROM_EMAIL",
                "phone": "SCOUT_FROM_PHONE", "address": "SCOUT_FROM_ADDRESS", "calendar": "SCOUT_CALENDAR_URL",
                "preview_base": "SCOUT_PREVIEW_BASE"}


def profile() -> dict:
    return {k: os.environ.get(v, "").strip() for k, v in PROFILE_KEYS.items()}


# The playbook (and US CAN-SPAM) needs these in every sales email. Without them a draft has "[your ...]" blanks and
# can't legally be sent, so we don't draft at all until they're set.
SENDER_REQUIRED = (("name", "your name"), ("business", "your business name"), ("address", "your mailing address"))
SENDER_MESSAGE = "Add your name and mailing address in Settings, then draft"


class SenderMissing(ValueError):
    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__(f"{SENDER_MESSAGE} (missing: {', '.join(missing)})")


def sender_missing(prof: dict | None = None) -> list[str]:
    prof = prof if prof is not None else profile()
    return [label for k, label in SENDER_REQUIRED if not (prof.get(k) or "").strip()]


def has_blanks(e: dict | None) -> bool:
    """A draft written while Settings were empty: it still says [your name] / [your mailing address]."""
    return bool(e) and e.get("status", "draft") == "draft" and "[your" in (e.get("body", "") + e.get("subject", ""))


def site_dir(scan_id: str, slug: str) -> Path:
    return REPORTS / scan_id / "sites" / slug


# ---------------------------------------------------------------- what we know about them
def _brand(b: dict) -> dict:
    """The build's brand facts; for sites built before those were saved, read the cached Google details."""
    if b.get("brand"):
        return b["brand"]
    out = {"summary": "", "reviews": [], "kind": (b.get("facts") or {}).get("cuisine", "")}
    cache = REPORTS / b["scan_id"] / "sites" / ".cache"
    for f in cache.glob("*.json") if cache.exists() else []:
        try:
            d = json.loads(f.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if (d.get("displayName") or {}).get("text", "").strip().lower() != b["name"].strip().lower():
            continue
        out["summary"] = ((d.get("editorialSummary") or {}).get("text") or "").strip()
        out["price_level"] = d.get("priceLevel", "")
        for rv in d.get("reviews") or []:
            txt = ((rv.get("originalText") or rv.get("text") or {}).get("text") or "").strip()
            if (rv.get("rating") or 0) >= 4 and len(txt) >= 40:
                out["reviews"].append({"text": txt[:400], "rating": rv.get("rating"), "when": rv.get("relativePublishTimeDescription", "")})
        break
    return out


def preview_link(b: dict, prof: dict) -> str:
    """The online preview for this restaurant, if it's published (see mailer/publish.py)."""
    from .publish import link_for
    return link_for(b["scan_id"], b["slug"])


def facts_for(b: dict, prof: dict) -> dict:
    """Everything the writer may use, and nothing else (so it can't invent facts)."""
    f, br = b.get("facts") or {}, _brand(b)
    status = (b.get("old") or {}).get("status", "no_site")
    rework = status == "has_site"
    return {
        "restaurant": b["name"], "kind_of_place": br.get("kind") or f.get("cuisine", ""),
        "neighborhood": br.get("short_address") or f.get("address", ""), "city": f.get("city", ""),
        "google_rating": f.get("rating"), "google_reviews": f.get("reviews_count"),
        "price_level": br.get("price_level", ""), "google_summary": br.get("summary", ""),
        "their_story_from_their_site": br.get("about", ""),
        "what_guests_say": [r["text"] for r in br.get("reviews", [])][:4],
        "services": f.get("services", []),
        "takes_bookings": bool(f.get("reserve_url")), "booking_link_found": f.get("reserve_url", ""),
        "online_ordering_link_found": f.get("order_url", ""), "instagram": (f.get("socials") or {}).get("instagram", ""),
        "web_presence_today": STATUS_PHRASE.get(status, status), "status": status,
        "current_site": (b.get("old") or {}).get("url", "") if rework else "",
        "score_before": (b.get("old") or {}).get("score") if status in ("has_site", "directory_site") else None,
        "score_after": (b.get("new") or {}).get("score"),
        "changes": [{"change": c["change"], "why_it_helps": c["why"], "before": c.get("before", "")}
                    for c in b.get("changes", [])],
        "kept_from_their_site": b.get("kept", []),
        "site_design": {"layout": b.get("layout", ""), "why": b.get("layout_why", ""),
                        "colors_from": (b.get("theme") or {}).get("palette_from", ""), "dark": (b.get("theme") or {}).get("dark")},
        "tone": VOICE.get(b.get("layout", ""), VOICE["bold"]),
        "preview_link": preview_link(b, prof), "booking_link": prof.get("calendar", ""),
        "sender_name": prof.get("name", ""), "sender_business": prof.get("business", ""),
    }


# ---------------------------------------------------------------- footer and checks (always ours, never the model's)
def footer(prof: dict) -> str:
    sig = [x for x in (prof.get("name"), prof.get("business"), prof.get("phone"), prof.get("email")) if x]
    lines = ["", "\n".join(sig) if sig else "[your name]"]
    lines.append(prof.get("address") or "[your mailing address: required by law in marketing email]")
    lines.append("If you'd rather not hear from me, just reply \"no thanks\" and I won't email again.")
    return "\n".join(lines)


def ask_line(prof: dict) -> str:
    cal = prof.get("calendar")
    return ("Would you be open to a quick 15-minute Google Meet this week so I can walk you through it? "
            "A phone call works too if that's easier." + (f" You can pick a time here: {cal}" if cal else " Just reply with a time that works."))


# The call ask counts if it names Google Meet, a video call or a quick call (older drafts said Zoom).
ASK_RX = re.compile(r"google meet|\bmeet\b.{0,20}(call|link)|video call|quick (phone )?call|\bzoom\b", re.I)


def finish(body: str, prof: dict) -> str:
    body = body.strip()
    if not ASK_RX.search(body):
        body += "\n\n" + ask_line(prof)
    return body + "\n" + footer(prof)


# ---------------------------------------------------------------- template writer (no AI)
def short_name(name: str) -> str:
    """'炭火焼鳥㐂どり。 Sumibiyakitori Kidori.' -> 'Sumibiyakitori Kidori'; 'Goki - Bakehouse & Coffee Shop' -> 'Goki'."""
    n = re.sub(r"[^\x00-\x7f]+", " ", name)
    n = re.split(r"\s[-|–—:]\s|\(|/", n)[0]
    n = " ".join(n.split()).strip(" .,-")
    return n or name.strip()


# Which changes matter most for each kind of place: words to look for in a change, most important first.
PRIORITY = {
    "editorial": ["book", "reserv", "photo", "story", "about", "google", "phone"],
    "cozy": ["photo", "menu", "order", "hour", "google", "instagram", "phone"],
    "bold": ["order", "phone", "menu", "photo", "review", "google"],
    "market": ["order", "menu", "hour", "phone", "google", "direction"],
}


def ranked_changes(fx: dict, layout: str) -> list[dict]:
    words = PRIORITY.get(layout, PRIORITY["bold"])
    def rank(c):
        t = c["change"].lower()
        return next((i for i, w in enumerate(words) if w in t), len(words))
    return sorted(fx["changes"], key=rank)


def _sentence(s: str) -> str:
    s = s.strip().rstrip(".")
    return s[:1].upper() + s[1:] + "."


PRAISE_RX = re.compile(r"\b(amazing|best|delicious|love[ds]?|perfect(ly)?|favou?rite|incredible|outstanding|fantastic|"
                       r"excellent|authentic|fresh|melts?|must[- ]try|worth|gem|cozy|beautiful|attentive|so good)\b", re.I)


def best_quote(reviews: list[str]) -> str:
    """The most glowing single sentence from their reviews, short enough to quote."""
    best, top = "", 0
    for rv in reviews:
        for sent in re.split(r"(?<=[.!?])\s+", rv.replace("\n", " ")):
            sent = sent.strip()
            if not 25 <= len(sent) <= 130 or sent.endswith("…"):
                continue
            hits = len(PRAISE_RX.findall(sent))
            if hits > top:
                best, top = sent, hits
    best = best[:1].upper() + best[1:]
    if best and best[-1] not in ".!?":
        best += "."
    return best


def _praise(fx: dict) -> str:
    """A specific, true opener about them: rating, and how Google sums them up."""
    out = ""
    if fx["google_rating"] and fx["google_reviews"]:
        out = f"{fx['google_rating']}★ from {fx['google_reviews']:,} Google reviews"
    return out


def template_email(b: dict, prof: dict) -> dict:
    fx = facts_for(b, prof)
    name, layout = short_name(fx["restaurant"]), b.get("layout", "bold")
    city = (fx["city"] or "").split(",")[0] or "your area"
    praise = _praise(fx)
    hello = {"editorial": f"Hello {name} team,", "cozy": f"Hi {name} team,"}.get(layout, f"Hi {name} team,")
    me = f"I'm {prof['name'] or '[your name]'}" + (f" from {prof['business']}" if prof.get("business") else "")
    intro = f"{me}. I build websites for independent restaurants around {city}."
    if praise:
        intro += f" I came across {name} ({praise}), and " + {
            "editorial": "it's clearly a place people seek out.", "cozy": "it looks like exactly the kind of spot people make a detour for.",
            "market": "it's obviously a local favorite."}.get(layout, "it's easy to see why people love it.")
    if fx["google_summary"]:
        intro += f" {_sentence(fx['google_summary'])}" if len(fx["google_summary"]) < 140 else ""
    q = best_quote(fx["what_guests_say"])
    if q and layout in ("editorial", "cozy", "bold"):
        intro += f' One guest wrote: "{q}"'
    link = f"\n\nHere's the preview: {fx['preview_link']}" if fx["preview_link"] else ""
    top = ranked_changes(fx, layout)[:3]
    bullets = "\n".join(f"- {_sentence(c['change'].split(', with ')[0].split(': ')[0])} {_sentence(c['why_it_helps'].split('. ')[0])}" for c in top)
    if fx["status"] == "has_site":
        kept = " I kept your " + " and ".join(k.lower().replace("your ", "") for k in fx["kept_from_their_site"][:2]) + \
               ", so it still feels like you." if fx["kept_from_their_site"] else ""
        middle = (f"I looked at your current website and noticed a few things that are probably costing you customers, "
                  f"so I built a preview with them fixed.{kept} The main changes:\n\n{bullets}")
        subject = f"a few fixes for {name}'s website"
    else:
        where = {"social_only": "a social media page", "ordering_only": "an ordering page you don't control",
                 "directory_site": "a directory page someone else made", "down": "a site that isn't loading",
                 "parked": "a parked domain page"}.get(fx["status"], "just a map listing")
        middle = (f"Right now, when someone searches for {name}, they find {where}. "
                  f"So I went ahead and built a preview of what your own site could look like, using your real photos, "
                  f"hours and reviews. It gives you:\n\n{bullets}")
        subject = f"a website preview for {name}"
    body = f"{hello}\n\n{intro}\n\n{middle}{link}\n\n{ask_line(prof)}\n\nThanks,"
    return {"subject": subject, "body": body.strip() + "\n" + footer(prof), "how": "template"}


# ---------------------------------------------------------------- Claude writer
SCHEMA = {
    "type": "object",
    "properties": {
        "subject": {"type": "string"},
        "body": {"type": "string", "description": "Greeting through the sign-off ('Thanks,'), WITHOUT signature, address or opt-out line."},
        "tailoring": {"type": "array", "items": {"type": "string"},
                      "description": "The restaurant-specific details this email uses, for the reviewer."},
    },
    "required": ["subject", "body", "tailoring"],
    "additionalProperties": False,
}


def claude_email(b: dict, prof: dict) -> dict:
    import anthropic  # pip install anthropic

    client = anthropic.Anthropic()
    system = (PLAYBOOK.read_text(encoding="utf-8") + "\n\n## Your job\n"
              "Write one cold outreach email to the restaurant described in the JSON the user sends. "
              "Tailor it to this restaurant: open with a specific, true detail about them (what guests praise, a dish, "
              "their story, their neighborhood), match the 'tone' field to how the place feels, and pick the changes "
              "that matter most for this kind of place (e.g. booking for an omakase counter, ordering for a noodle shop, "
              "photos for a bakery). Use only facts in the JSON; never invent dishes, numbers or history. If "
              "preview_link is empty, offer to show the preview on the call instead of linking it. End the body "
              "with the ask: a 15-minute Google Meet to walk them through the preview, or a phone call if that's easier for them (include booking_link if given) and a sign-off line like 'Thanks,'. Don't add a "
              "signature, address or opt-out line: those are appended automatically.")
    resp = client.beta.messages.create(
        model=MODEL, max_tokens=4000,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": json.dumps(facts_for(b, prof), ensure_ascii=False, indent=1)}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined to write this one")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("the draft was cut off")
    data = json.loads(next(x.text for x in resp.content if x.type == "text"))
    return {"subject": data["subject"].strip(), "body": finish(data["body"], prof), "how": "Claude",
            "tailoring": data.get("tailoring", [])}


def claude_ready() -> tuple[bool, str]:
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False, "the anthropic package isn't installed"
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True, ""
    if (Path.home() / ".config" / "anthropic").exists():
        return True, ""   # signed in with `ant auth login`
    return False, "no Anthropic key saved in Settings"


# ---------------------------------------------------------------- entry points
def to_address(b: dict) -> str:
    return (b.get("facts") or {}).get("email", "")


def ensure_contact(scan_id: str, slug: str, b: dict | None = None, force: bool = False) -> dict:
    """Look for their email if we haven't yet (older builds) or when asked again; saves it in build.json."""
    f = site_dir(scan_id, slug) / "build.json"
    b = b if b is not None else json.loads(f.read_text())
    if force or "contact" not in b or not to_address(b):   # no address yet: search again on every draft
        from .contacts import apply_contact
        apply_contact(b)
        f.write_text(json.dumps(b, indent=1), encoding="utf-8")
    return b["contact"]


def find_address(scan_id: str, slug: str) -> dict:
    """The "Find their email" button: search again and fill the To line of the draft if it's empty."""
    f = site_dir(scan_id, slug) / "build.json"
    b = json.loads(f.read_text())
    c = ensure_contact(scan_id, slug, b, force=True)
    em = site_dir(scan_id, slug) / "email.json"
    if em.exists():
        e = json.loads(em.read_text())
        if not e.get("to") and to_address(b):
            e["to"] = to_address(b)
        e.update(to_source=(b["facts"].get("email_source") or c.get("source", "")) if e.get("to") else "",
                 to_confidence=b["facts"].get("email_confidence", "") if e.get("to") else "", contact_note=c.get("note", ""),
                 contact_marker="" if e.get("to") and e.get("to") != c.get("email") else c.get("marker", "") if not e.get("to") or c.get("confidence") == "check" else "")
        em.write_text(json.dumps(e, indent=1), encoding="utf-8")
        c = {**c, "to": e["to"]}
    from team.activity import log as feed
    feed("writer", f"Found {b['name']}'s email: {c['email']} ({c['source']})" if c.get("email")
         else f"No email found for {b['name']}: {c.get('note', '')}", "done", scan_id=scan_id, slug=slug)
    return c


def draft(scan_id: str, slug: str, use_claude: bool = True) -> dict:
    prof = profile()
    missing = sender_missing(prof)
    if missing:   # checked before anything else: no preview publish, no Claude call, no half-blank draft
        raise SenderMissing(missing)
    d = site_dir(scan_id, slug)
    b = json.loads((d / "build.json").read_text())
    old = json.loads((d / "email.json").read_text()) if (d / "email.json").exists() else {}
    note = ""
    from . import publish
    if publish.ready():   # put the preview online first so the email can link to it
        try:
            publish.publish(scan_id, slug)
        except Exception as e:
            note = f"Couldn't publish the preview ({str(e)[:120]}), so this email has no link. "
    ok, why = claude_ready()
    out = None
    if use_claude and ok:
        try:
            out = claude_email(b, prof)
        except Exception as e:  # any API problem: fall back to the template so there's always a draft
            note += f"Claude couldn't write it ({type(e).__name__}: {str(e)[:160]}), so this is the template version."
    elif use_claude:
        note += f"Template version: {why}. Add a key in Settings for emails Claude writes for each restaurant."
    if out is None:
        out = template_email(b, prof)
    missing = [label for k, label in (("name", "your name"), ("address", "your mailing address"),
                                      ("calendar", "a booking link (Google Calendar booking page or Calendly)")) if not prof.get(k)]
    contact = ensure_contact(scan_id, slug, b)
    fx = b.get("facts") or {}
    rec = {"to": to_address(b), "to_source": fx.get("email_source", "their website" if fx.get("email") else ""),
           "to_confidence": fx.get("email_confidence", ""), "contact_note": contact.get("note", ""),
           "contact_marker": "" if fx.get("email") and fx.get("email_confidence") != "check" else contact.get("marker", ""),
           "subject": out["subject"], "body": out["body"], "how": out["how"], "preview": preview_link(b, prof),
           "tailoring": out.get("tailoring", []), "note": note, "missing_profile": missing,
           "drafted": dt.datetime.now().isoformat(timespec="seconds"), "status": "draft",
           "first_draft": {"subject": out["subject"], "body": out["body"]}}
    if old.get("to") and not rec["to"] or old.get("to_source") == "you added it":   # keep an address the owner typed
        rec.update(to=old["to"], to_source=old.get("to_source", ""), to_confidence=old.get("to_confidence", ""),
                   contact_marker=old.get("contact_marker", ""))
    (d / "email.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    from team.activity import log as feed
    feed("writer", f"Drafted the email for {b['name']} ({rec['how']})", "done", scan_id=scan_id, slug=slug)
    return rec


def add_preview_link(scan_id: str, slug: str) -> dict | None:
    """Publish the preview and put its link into an existing draft (before the call ask). None if nothing changed."""
    from . import publish
    f = site_dir(scan_id, slug) / "email.json"
    e = json.loads(f.read_text())
    if e.get("status", "draft") != "draft" or not publish.ready():
        return None
    url = publish.publish(scan_id, slug)
    if not url or url in e.get("body", ""):
        return None
    paras = e["body"].split("\n\n")
    at = next((i for i, p in enumerate(paras) if ASK_RX.search(p)), max(1, len(paras) - 2))
    paras.insert(at, f"Here's the preview: {url}")
    e.update(body="\n\n".join(paras), preview=url)
    f.write_text(json.dumps(e, indent=1), encoding="utf-8")
    return e


def save_edit(scan_id: str, slug: str, subject: str, body: str, status: str | None = None, to: str | None = None) -> dict:
    f = site_dir(scan_id, slug) / "email.json"
    rec = json.loads(f.read_text())
    rec.update(subject=subject, body=body, edited=dt.datetime.now().isoformat(timespec="seconds"))
    if to is not None:
        if to.strip() and to.strip() != rec.get("to"):
            rec.update(to_source="you added it", to_confidence="", contact_marker="")   # the owner's own address: no marker
        rec["to"] = to.strip()
        if not rec["to"] and not rec.get("contact_marker"):
            rec["contact_marker"] = "No email found"
    if status in ("draft", "sent", "replied", "meeting", "won", "not_interested"):
        rec["status"] = status
        if status == "not_interested":
            from .publish import unpublish
            unpublish(scan_id, slug)
        rec.setdefault("history", []).append({"status": status, "at": rec["edited"]})
    f.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def load(scan_id: str, slug: str) -> dict | None:
    f = site_dir(scan_id, slug) / "email.json"
    return json.loads(f.read_text()) if f.exists() else None
