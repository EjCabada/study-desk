"""Parse Canvas iCalendar feeds and normalize assignment events."""

from __future__ import annotations

import datetime
import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from study_desk.vault.layout import ASU_COURSE_RE, EXAM_RE, PREFIX_COURSE_RE, normalize_course_name

from .html import html_to_markdown

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None  # type: ignore


def parse_course_aliases(raw: str) -> Dict[str, str]:
    """Parse COURSE_ALIASES from `key=VAL, key2=VAL2` or JSON dict string."""
    aliases: Dict[str, str] = {}
    s = (raw or "").strip()
    if not s:
        return aliases
    if s.startswith("{"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                for k, v in obj.items():
                    ks = str(k).strip()
                    vs = str(v).strip()
                    if ks and vs:
                        aliases[ks] = vs
                return aliases
        except ValueError:
            pass
    for part in re.split(r"[,;\n]+", s):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        ks, vs = k.strip(), v.strip()
        if ks and vs:
            aliases[ks] = vs
    return aliases


def _match_alias(text: str, aliases: Optional[Dict[str, str]]) -> Optional[str]:
    if not aliases or not text:
        return None
    low = text.lower()
    for key in sorted(aliases.keys(), key=len, reverse=True):
        if key.lower() == low or key.lower() in low:
            return normalize_course_name(aliases[key])
    return None


def extract_course_and_title(
    summary: str,
    aliases: Optional[Dict[str, str]] = None,
) -> Tuple[str, str]:
    """
    Extract course code from bracketed suffix (`[2026FallB-X-REL321-12345]`, `[REL 321]`),
    leading prefix (`REL321: Title`), or COURSE_ALIASES, and return (course, clean_title).
    """
    raw = summary.strip() or "Untitled Assignment"
    course = "General"
    clean = raw

    matches = list(re.finditer(r"\[([^\[\]]+)\]", raw))
    if matches:
        # Prefer the last bracket group matching an alias or course code
        target_m = matches[-1]
        for m in reversed(matches):
            inner_cand = m.group(1).strip()
            if _match_alias(inner_cand, aliases) or ASU_COURSE_RE.search(inner_cand):
                target_m = m
                break
        inner = target_m.group(1).strip()
        aliased = _match_alias(inner, aliases)
        m_asu = ASU_COURSE_RE.search(inner)
        if aliased:
            course = aliased
        elif m_asu:
            course = f"{m_asu.group(1).upper()}{m_asu.group(2).upper()}"
        else:
            sanitized = re.sub(r"[^A-Za-z0-9_-]+", "-", inner).strip("-")
            if sanitized:
                course = sanitized[:32]
        clean = (raw[:target_m.start()] + raw[target_m.end():]).strip()
        clean = re.sub(r"\s{2,}", " ", clean).strip(" -–—:")
        if not clean:
            clean = raw

    if course == "General":
        m_pre = PREFIX_COURSE_RE.match(clean)
        if m_pre:
            course = f"{m_pre.group(1).upper()}{m_pre.group(2).upper()}"
            rest = m_pre.group(3).strip()
            if rest:
                clean = rest

    if course == "General":
        aliased = _match_alias(raw, aliases)
        if aliased:
            course = aliased

    # Allow COURSE_ALIASES to remap an extracted course code as well
    if aliases:
        remapped = _match_alias(course, aliases)
        if remapped and course != "General":
            for k, v in aliases.items():
                if k.strip().lower() == course.lower():
                    course = normalize_course_name(v)
                    break

    return course, clean


def classify_event_kind(title: str) -> str:
    return "exam" if EXAM_RE.search(title or "") else "assignment"


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return (slug[:64].rstrip("-")) or "assignment"


def unescape_ics_text(val: str) -> str:
    # Order matters: process escaped backslash last via placeholder or single-pass regex
    def _repl(m: re.Match) -> str:
        ch = m.group(1)
        if ch in ("n", "N"):
            return "\n"
        if ch == ",":
            return ","
        if ch == ";":
            return ";"
        if ch == "\\":
            return "\\"
        return ch

    return re.sub(r"\\([nN,;\\])", _repl, val)


def parse_ics_datetime(raw_val: str, params: Dict[str, str]) -> Tuple[Optional[int], int, str]:
    """
    Returns (due_epoch, has_time, due_iso_str) matching todo's DB convention:
      - DATE-only -> local 23:59:00, has_time=0, YYYY-MM-DD
      - DATE-TIME -> local epoch, has_time=1, YYYY-MM-DDTHH:MM
    """
    val = raw_val.strip()
    local_tz = datetime.datetime.now().astimezone().tzinfo

    # Date-only: YYYYMMDD or VALUE=DATE
    m_date = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", val)
    if m_date or params.get("VALUE", "").upper() == "DATE":
        if m_date:
            y, mo, d = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
            dt_date = datetime.date(y, mo, d)
            dt_local = datetime.datetime.combine(dt_date, datetime.time(23, 59, 0)).replace(
                tzinfo=local_tz
            )
            return int(dt_local.timestamp()), 0, dt_date.isoformat()

    m_dt = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z)?", val)
    if m_dt:
        y, mo, d = int(m_dt.group(1)), int(m_dt.group(2)), int(m_dt.group(3))
        hh, mm, ss = int(m_dt.group(4)), int(m_dt.group(5)), int(m_dt.group(6))
        is_utc = bool(m_dt.group(7))
        tz = local_tz
        if is_utc:
            tz = datetime.timezone.utc
        elif "TZID" in params and ZoneInfo is not None:
            try:
                tz = ZoneInfo(params["TZID"])
            except Exception:
                tz = local_tz
        dt_obj = datetime.datetime(y, mo, d, hh, mm, ss, tzinfo=tz)
        dt_local = dt_obj.astimezone(local_tz)
        return int(dt_local.timestamp()), 1, dt_local.strftime("%Y-%m-%dT%H:%M")

    return None, 0, ""


def parse_ics_events(
    ics_text: str,
    aliases: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    # RFC 5545 unfolding: CRLF or LF followed by single SPACE or HTAB
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    lines = unfolded.splitlines()

    events: List[Dict[str, Any]] = []
    cur_props: Optional[Dict[str, Tuple[Dict[str, str], str]]] = None

    for raw_line in lines:
        line = raw_line.rstrip("\r")
        if line == "BEGIN:VEVENT":
            cur_props = {}
            continue
        if line == "END:VEVENT":
            if cur_props is not None:
                events.append(_build_event(cur_props, aliases=aliases))
            cur_props = None
            continue
        if cur_props is None or ":" not in line:
            continue

        head, value = line.split(":", 1)
        parts = head.split(";")
        prop_name = parts[0].strip().upper()
        params: Dict[str, str] = {}
        for p in parts[1:]:
            if "=" in p:
                pk, pv = p.split("=", 1)
                params[pk.strip().upper()] = pv.strip().strip('"')
        cur_props[prop_name] = (params, value)

    return [ev for ev in events if ev.get("uid") or ev.get("raw_summary")]


def _build_event(
    props: Dict[str, Tuple[Dict[str, str], str]],
    aliases: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    summary_raw = unescape_ics_text(props.get("SUMMARY", ({}, ""))[1])
    course, title = extract_course_and_title(summary_raw, aliases=aliases)

    uid = unescape_ics_text(props.get("UID", ({}, ""))[1]).strip()
    if not uid:
        uid = hashlib.sha1(f"{course}:{title}".encode("utf-8")).hexdigest()[:16]

    url = unescape_ics_text(props.get("URL", ({}, ""))[1]).strip()

    dt_params, dt_val = props.get("DTSTART") or props.get("DTEND") or ({}, "")
    due_epoch, has_time, due_iso = parse_ics_datetime(dt_val, dt_params)

    alt_desc = unescape_ics_text(props.get("X-ALT-DESC", ({}, ""))[1]).strip()
    plain_desc = unescape_ics_text(props.get("DESCRIPTION", ({}, ""))[1]).strip()

    body_md = ""
    if alt_desc:
        body_md = html_to_markdown(alt_desc)
    if not body_md and plain_desc:
        if "<" in plain_desc and ">" in plain_desc and re.search(r"</?(p|div|br|li|a|strong|em)\b", plain_desc, re.I):
            body_md = html_to_markdown(plain_desc)
        else:
            body_md = re.sub(r"\n{3,}", "\n\n", plain_desc).strip()

    # Canvas sometimes embeds a "View assignment" URL only in DESCRIPTION if URL property is omitted
    if not url and plain_desc:
        m_url = re.search(r"https?://[^\s<>\"]+", plain_desc)
        if m_url:
            url = m_url.group(0).rstrip(".,);")

    return {
        "uid": uid,
        "raw_summary": summary_raw,
        "course": course,
        "title": title,
        "kind": classify_event_kind(title),
        "due_epoch": due_epoch,
        "has_time": has_time,
        "due_iso": due_iso,
        "url": url,
        "body_md": body_md,
    }


def assign_unique_slugs(events: List[Dict[str, Any]]) -> None:
    used: Dict[Tuple[str, str], str] = {}
    for ev in events:
        course = ev["course"]
        base_slug = slugify(ev["title"])
        key = (course, base_slug)
        if key not in used or used[key] == ev["uid"]:
            used[key] = ev["uid"]
            ev["slug"] = base_slug
        else:
            short_h = hashlib.sha1(ev["uid"].encode("utf-8")).hexdigest()[:6]
            ev["slug"] = f"{base_slug}-{short_h}"
