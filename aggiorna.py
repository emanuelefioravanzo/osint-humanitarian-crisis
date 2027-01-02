import os
import re
import json
import math
import time
import uuid
import sqlite3
import argparse
import requests
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta
from typing import Literal, Optional
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

# --- CONFIGURAZIONE ---
DB_FILE = "crisi.db"
JSON_FILE = "crisi.json"
MODEL_LLM = "gemini-3.5-flash-lite"
MODEL_EMBED = "gemini-embedding-2"
MAX_ITEMS_PER_RUN = 40
ARCHIVE_DAYS_CHRONIC = 45   # Conflitti, carestie, epidemie, sfollati
ARCHIVE_DAYS_SUDDEN = 10    # Disastri naturali improvvisi (cicloni, terremoti, alluvioni)
MAX_REPORT_AGE_DAYS = 7     # Ignora report/news più vecchi di 7 giorni

# Paesi con piena capacità autonoma di gestione emergenze (esclude allerte Orange locali)
HIGH_CAPACITY_ISO3 = {
    "USA", "CAN", "GBR", "FRA", "DEU", "ITA", "ESP", "PRT", "NLD", "BEL",
    "CHE", "AUT", "SWE", "NOR", "DNK", "FIN", "JPN", "KOR", "AUS", "NZL", "SGP"
}

HEADERS = {
    "User-Agent": "HumanitarianOSINTMonitor/2.1 (contact: osint-monitor@example.org)"
}

client = genai.Client()


# --- SCHEMI PYDANTIC (Structured Output) ---
class CrisisDecision(BaseModel):
    reasoning: str = Field(description="1 breve frase che spiega perché ignorare, aggiornare o creare.")
    action: Literal["ignore", "update", "new"]
    event_id: Optional[str] = Field(default=None, description="ID esatto dell'evento esistente se action='update'.")
    title: Optional[str] = Field(default=None, description="Titolo chiaro e fattuale in inglese.")
    country: Optional[str] = Field(default=None, description="Nome del Paese in inglese.")
    country_iso: Optional[str] = Field(default=None, description="Codice ISO-3 maiuscolo (es. SDN, UKR, COD, PSE).")
    location_name: Optional[str] = Field(default=None, description="Città o regione colpita (es. 'El Fasher, North Darfur').")
    category: Optional[Literal["conflict", "disaster", "epidemic", "displacement", "famine"]] = None
    severity: Optional[int] = Field(default=3, ge=1, le=5, description="Gravità da 1 (moderata) a 5 (catastrofica).")
    summary: Optional[str] = Field(default=None, description="Riassunto fattuale in inglese (max 2-3 frasi).")


class MergeDecision(BaseModel):
    should_merge: bool = Field(description="True solo se i due eventi descrivono esattamente la stessa crisi.")
    reasoning: str


# --- DATABASE SQLITE ---
def init_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS raw_reports (
            source_id TEXT PRIMARY KEY,
            url TEXT,
            fetched_at TEXT
        );
        CREATE TABLE IF NOT EXISTS events (
            event_id TEXT PRIMARY KEY,
            country TEXT NOT NULL,
            country_iso TEXT NOT NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            location_name TEXT,
            lat REAL DEFAULT 0.0,
            lon REAL DEFAULT 0.0,
            severity INTEGER DEFAULT 3,
            status TEXT DEFAULT 'active',
            embedding TEXT,
            created_at TEXT,
            last_updated TEXT
        );
        CREATE TABLE IF NOT EXISTS updates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL,
            time TEXT NOT NULL,
            text TEXT NOT NULL,
            source TEXT,
            url TEXT,
            FOREIGN KEY (event_id) REFERENCES events(event_id)
        );
        CREATE TABLE IF NOT EXISTS geo_cache (
            query TEXT PRIMARY KEY,
            lat REAL,
            lon REAL
        );
        CREATE INDEX IF NOT EXISTS idx_events_status_iso ON events(status, country_iso);
    """)
    conn.commit()
    return conn


# --- UTILITY ---
def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def parse_any_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    try:
        dt = parsedate_to_datetime(date_str)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def clean_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw_html)
    return re.sub(r"\s+", " ", text).strip()[:700]


def cosine_similarity(v1: list[float], v2: list[float]) -> float:
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0
    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = math.sqrt(sum(a * a for a in v1))
    norm2 = math.sqrt(sum(b * b for b in v2))
    return dot / (norm1 * norm2) if norm1 and norm2 else 0.0


def get_embedding(text: str) -> list[float]:
    try:
        res = client.models.embed_content(model=MODEL_EMBED, contents=text)
        return list(res.embeddings[0].values)
    except Exception as e:
        print(f"[WARN] Errore embedding: {e}")
        return []


def geocode(conn, location_name: str, country: str) -> tuple[float, float]:
    query = f"{location_name or ''}, {country or ''}".strip(", ")
    if not query:
        return 0.0, 0.0

    cur = conn.cursor()
    row = cur.execute("SELECT lat, lon FROM geo_cache WHERE query = ?", (query.lower(),)).fetchone()
    if row:
        return float(row["lat"]), float(row["lon"])

    for q in [query, country]:
        if not q:
            continue
        try:
            time.sleep(1.1)  # Rispetta il rate limit di Nominatim (1 req/sec)
            res = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": q, "format": "json", "limit": 1},
                headers=HEADERS,
                timeout=10,
            )
            res.raise_for_status()
            data = res.json()
            if data:
                lat, lon = float(data[0]["lat"]), float(data[0]["lon"])
                cur.execute(
                    "INSERT OR REPLACE INTO geo_cache (query, lat, lon) VALUES (?, ?, ?)",
                    (query.lower(), lat, lon),
                )
                conn.commit()
                return lat, lon
        except Exception as e:
            print(f"[WARN] Geocoding fallito per '{q}': {e}")
    return 0.0, 0.0


# --- RACCOLTA FONTI OSINT (SOLO ATTUALI) ---
def fetch_rss(url: str, prefix: str, source_name: str, limit: int = 30) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_REPORT_AGE_DAYS)
    try:
        res = requests.get(url, headers=HEADERS, timeout=20)
        res.raise_for_status()
        root = ET.fromstring(res.content)
        items = []
        for item in root.findall(".//item")[:limit]:
            guid = (item.findtext("guid") or item.findtext("link") or "").strip()
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date_raw = (item.findtext("pubDate") or "").strip()
            desc = clean_html(item.findtext("description") or "")

            if not title or not guid:
                continue

            dt = parse_any_date(pub_date_raw)
            if dt and dt < cutoff:
                continue

            clean_id = re.sub(r"[^a-zA-Z0-9_-]", "", guid.split("/")[-1])[:64]
            items.append({
                "source_id": f"{prefix}_{clean_id}",
                "source": source_name,
                "title": title,
                "description": desc,
                "url": link,
                "date": dt.strftime("%Y-%m-%d %H:%M UTC") if dt else pub_date_raw,
                "lat": None,
                "lon": None,
            })
        print(f"[FETCH] {source_name} ({prefix}): {len(items)} elementi recenti")
        return items
    except Exception as e:
        print(f"[ERR] {source_name} ({prefix}): {e}")
        return []


def fetch_reliefweb_current_disasters(limit: int = 30) -> list[dict]:
    """Pesca i disastri con status='current' dall'API ReliefWeb."""
    url = "https://api.reliefweb.int/v1/disasters"
    payload = {
        "appname": "humanitarian-osint-monitor",
        "limit": limit,
        "filter": {"field": "status", "value": "current"},
        "fields": {
            "include": ["id", "name", "description", "status", "date", "primary_country", "url"]
        },
        "sort": ["date.created:desc"],
    }
    try:
        res = requests.post(url, json=payload, headers=HEADERS, timeout=20)
        res.raise_for_status()
        data = res.json().get("data", [])
        items = []
        for entry in data:
            fields = entry.get("fields", {})
            country = fields.get("primary_country", {}).get("name", "Unknown")
            created_raw = fields.get("date", {}).get("created", "")
            dt = parse_any_date(created_raw)
            items.append({
                "source_id": f"rw_cur_{entry.get('id')}",
                "source": "ReliefWeb Ongoing Disasters (UN OCHA)",
                "title": fields.get("name", ""),
                "description": clean_html(fields.get("description") or f"Ongoing UN-tracked disaster in {country}"),
                "url": fields.get("url", ""),
                "date": dt.strftime("%Y-%m-%d %H:%M UTC") if dt else created_raw,
                "lat": None,
                "lon": None,
            })
        print(f"[FETCH] ReliefWeb Disasters (status=current): {len(items)} elementi")
        return items
    except Exception as e:
        print(f"[ERR] ReliefWeb API: {e}")
        return []


def fetch_gdacs() -> list[dict]:
    """Pesca da GDACS GeoJSON solo eventi ancora in corso o terminati da meno di 3 giorni."""
    url = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/MAP"
    today = datetime.now(timezone.utc).date()
    try:
        res = requests.get(url, headers=HEADERS, timeout=20)
        res.raise_for_status()
        data = res.json()
        items = []
        for feat in data.get("features", []):
            props = feat.get("properties", {})
            alert_level = props.get("alertlevel", "Green")
            iso3 = (props.get("iso3") or "").upper()
            if alert_level == "Green":
                continue
            if alert_level == "Orange" and iso3 in HIGH_CAPACITY_ISO3:
                continue

            todate_dt = parse_any_date(props.get("todate") or props.get("fromdate") or "")
            if todate_dt and todate_dt.date() < (today - timedelta(days=3)):
                continue

            geom = (feat.get("geometry") or {}).get("coordinates", [0, 0])
            lon = geom[0] if len(geom) > 0 else 0.0
            lat = geom[1] if len(geom) > 1 else 0.0
            url_report = (props.get("url") or {}).get("report", "")

            items.append({
                "source_id": f"gdacs_{props.get('eventid')}_{props.get('episodeid')}",
                "source": f"GDACS ({alert_level} Alert)",
                "title": f"{props.get('name', '')} - {props.get('description', '')}".strip(" -"),
                "description": (
                    f"Alert: {alert_level}. Country: {props.get('country', '')}. "
                    f"From: {props.get('fromdate', '')} To: {props.get('todate', '')}. "
                    f"{clean_html(props.get('htmldescription', ''))}"
                ),
                "url": url_report,
                "date": props.get("fromdate", ""),
                "lat": lat,
                "lon": lon,
            })
        print(f"[FETCH] GDACS (Attivi): {len(items)} elementi")
        return items
    except Exception as e:
        print(f"[ERR] GDACS: {e}")
        return []


def gather_all_sources() -> list[dict]:
    return (
        fetch_reliefweb_current_disasters(limit=30)
        + fetch_rss("https://reliefweb.int/updates/rss.xml", "rw_upd", "ReliefWeb (UN OCHA)", limit=35)
        + fetch_rss("https://www.thenewhumanitarian.org/rss.xml", "tnh", "The New Humanitarian", limit=15)
        + fetch_rss("https://www.who.int/rss-feeds/news-releases.xml", "who", "WHO", limit=10)
        + fetch_gdacs()
    )


# --- MOTORE ANTI-DUPLICAZIONE ---
def find_top_candidates(conn, query_emb: list[float], top_k: int = 5) -> list[dict]:
    cur = conn.cursor()
    rows = cur.execute("""
        SELECT event_id, title, country, country_iso, category, embedding, last_updated
        FROM events
        WHERE status = 'active'
        ORDER BY last_updated DESC
    """).fetchall()

    scored = []
    for r in rows:
        emb = json.loads(r["embedding"]) if r["embedding"] else []
        sim = cosine_similarity(query_emb, emb) if query_emb and emb else 0.0
        scored.append((sim, r))

    scored.sort(key=lambda x: x[0], reverse=True)
    candidates = []
    for sim, r in scored[:top_k]:
        last_upd = cur.execute(
            "SELECT text FROM updates WHERE event_id = ? ORDER BY id DESC LIMIT 1",
            (r["event_id"],),
        ).fetchone()
        candidates.append({
            "event_id": r["event_id"],
            "title": r["title"],
            "country": r["country"],
            "country_iso": r["country_iso"],
            "category": r["category"],
            "similarity": round(sim, 3),
            "last_update": last_upd["text"] if last_upd else "",
        })
    return candidates


def analyze_report(item: dict, candidates: list[dict]) -> Optional[CrisisDecision]:
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    prompt = f"""
You are a senior OSINT analyst specializing strictly in ONGOING HUMANITARIAN CRISES active right now (Today's date: {today_str}).
Evaluate this NEW REPORT against the TOP MATCHING ACTIVE EVENTS.
TOP MATCHING ACTIVE EVENTS:
{json.dumps(candidates, ensure_ascii=False)}
NEW REPORT:
{json.dumps({k: v for k, v in item.items() if k not in ('lat', 'lon')}, ensure_ascii=False)}
RULES:
1. TEMPORAL VALIDITY: Today is {today_str}. IGNORE ("action": "ignore") any event or storm/earthquake whose end date is in the past or is a retrospective/historical summary. Accept ONLY crises actively ongoing today.
2. HUMANITARIAN CRISIS THRESHOLD: Accept ONLY emergencies causing acute civilian suffering or requiring international humanitarian aid:
   - Active armed conflicts, bombings, attacks on civilians, sieges.
   - Major ongoing natural disasters in vulnerable regions, or Red-level catastrophes.
   - Acute epidemics (cholera, Ebola, Mpox, severe outbreaks) or acute famine/malnutrition.
   - Mass displacement and refugee crises.
   IGNORE localized weather events or Orange alerts in high-income countries with full domestic response capacity unless an international humanitarian crisis is declared.
3. IGNORE non-crisis items: political statements, diplomatic resolutions, conferences, tenders, routine funding announcements, or general editorials.
4. ZERO DUPLICATES: If the report relates to ANY crisis in TOP MATCHING ACTIVE EVENTS (same country and same underlying conflict, disaster, or outbreak), you MUST choose "action": "update" and return its exact "event_id".
5. Choose "action": "new" ONLY if it is a genuinely distinct, currently active humanitarian emergency not listed above.
"""
    try:
        res = client.models.generate_content(
            model=MODEL_LLM,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=CrisisDecision,
                temperature=0.1,
            ),
        )
        return CrisisDecision.model_validate_json(res.text)
    except Exception as e:
        print(f"[ERR] Gemini su {item['source_id']}: {e}")
        return None


# --- ESPORTAZIONE ATOMICA JSON ---
def export_json(conn):
    cur = conn.cursor()
    events_rows = cur.execute("""
        SELECT event_id, title, country, country_iso, category, location_name,
               lat, lon, severity, status, last_updated
        FROM events
        WHERE status = 'active'
        ORDER BY last_updated DESC, severity DESC
    """).fetchall()

    output = {
        "last_updated": now_iso(),
        "total_active": len(events_rows),
        "events": [],
    }
    for ev in events_rows:
        upd_rows = cur.execute("""
            SELECT time, text, source, url
            FROM updates
            WHERE event_id = ?
            ORDER BY id DESC
            LIMIT 15
        """, (ev["event_id"],)).fetchall()
        output["events"].append({
            "event_id": ev["event_id"],
            "title": ev["title"],
            "country": ev["country"],
            "country_iso": ev["country_iso"],
            "category": ev["category"],
            "location": ev["location_name"],
            "lat": ev["lat"],
            "lon": ev["lon"],
            "severity": ev["severity"],
            "last_updated": ev["last_updated"],
            "updates": [dict(u) for u in upd_rows],
        })

    tmp_file = f"{JSON_FILE}.tmp"
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    os.replace(tmp_file, JSON_FILE)
    print(f"[EXPORT] Salvato {JSON_FILE} con {len(output['events'])} crisi attive.")


# --- PULIZIA AUTOMATICA E SETTIMANALE ---
def auto_archive_stale_events(conn):
    """Archivia i disastri improvvisi senza aggiornamenti da >10gg e le crisi croniche da >45gg."""
    cur = conn.cursor()
    cutoff_sudden = (datetime.now(timezone.utc) - timedelta(days=ARCHIVE_DAYS_SUDDEN)).strftime("%Y-%m-%d %H:%M UTC")
    cutoff_chronic = (datetime.now(timezone.utc) - timedelta(days=ARCHIVE_DAYS_CHRONIC)).strftime("%Y-%m-%d %H:%M UTC")

    cur.execute(
        "UPDATE events SET status = 'resolved' WHERE status = 'active' AND category = 'disaster' AND last_updated < ?",
        (cutoff_sudden,),
    )
    arch_sudden = cur.rowcount

    cur.execute(
        "UPDATE events SET status = 'resolved' WHERE status = 'active' AND category != 'disaster' AND last_updated < ?",
        (cutoff_chronic,),
    )
    arch_chronic = cur.rowcount
    conn.commit()
    if arch_sudden or arch_chronic:
        print(f"[ARCHIVE] Chiusi {arch_sudden} disastri e {arch_chronic} crisi croniche inattive.")


def run_cleanup(conn):
    auto_archive_stale_events(conn)
    cur = conn.cursor()
    active = cur.execute("""
        SELECT event_id, country_iso, title, embedding, last_updated
        FROM events WHERE status = 'active' ORDER BY last_updated DESC
    """).fetchall()

    merged_ids = set()
    merges = 0
    for i in range(len(active)):
        ev1 = active[i]
        if ev1["event_id"] in merged_ids or not ev1["embedding"]:
            continue
        emb1 = json.loads(ev1["embedding"])
        for j in range(i + 1, len(active)):
            ev2 = active[j]
            if ev2["event_id"] in merged_ids or ev1["country_iso"] != ev2["country_iso"] or not ev2["embedding"]:
                continue
            sim = cosine_similarity(emb1, json.loads(ev2["embedding"]))
            if sim < 0.82:
                continue
            prompt = (
                f"Do these two humanitarian events describe the EXACT same crisis?\n"
                f"Event A: {ev1['title']} ({ev1['country_iso']})\n"
                f"Event B: {ev2['title']} ({ev2['country_iso']})"
            )
            try:
                res = client.models.generate_content(
                    model=MODEL_LLM,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=MergeDecision,
                        temperature=0.0,
                    ),
                )
                decision = MergeDecision.model_validate_json(res.text)
                if decision.should_merge:
                    cur.execute("UPDATE updates SET event_id = ? WHERE event_id = ?", (ev1["event_id"], ev2["event_id"]))
                    cur.execute("UPDATE events SET status = 'merged' WHERE event_id = ?", (ev2["event_id"],))
                    conn.commit()
                    merged_ids.add(ev2["event_id"])
                    merges += 1
                    print(f"[MERGE] Fuso '{ev2['title']}' in '{ev1['title']}'")
            except Exception as e:
                print(f"[WARN] Errore controllo merge: {e}")

    print(f"[CLEANUP] Completato: {merges} duplicati fusi.")
    export_json(conn)


# --- MAIN ---
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup", action="store_true", help="Archivia vecchie crisi e fonde eventuali duplicati.")
    args = parser.parse_args()

    conn = init_db()
    auto_archive_stale_events(conn)

    if args.cleanup:
        run_cleanup(conn)
        conn.close()
        return

    raw_items = gather_all_sources()
    cur = conn.cursor()
    seen_ids = {r["source_id"] for r in cur.execute("SELECT source_id FROM raw_reports").fetchall()}
    new_items = [i for i in raw_items if i["source_id"] not in seen_ids][:MAX_ITEMS_PER_RUN]

    if not new_items:
        print("[INFO] Nessun nuovo report da analizzare.")
        export_json(conn)
        conn.close()
        return

    print(f"[INFO] Analisi di {len(new_items)} nuovi report...")
    new_count = 0
    upd_count = 0
    ign_count = 0
    ts = now_iso()

    for item in new_items:
        embed_text = f"{item['title']}. {item['description']}"
        emb = get_embedding(embed_text)
        candidates = find_top_candidates(conn, emb, top_k=5)
        decision = analyze_report(item, candidates)

        cur.execute(
            "INSERT OR IGNORE INTO raw_reports (source_id, url, fetched_at) VALUES (?, ?, ?)",
            (item["source_id"], item["url"], ts),
        )

        if not decision or decision.action == "ignore":
            ign_count += 1
            conn.commit()
            continue

        report_dt = parse_any_date(item.get("date", ""))
        upd_time = report_dt.strftime("%Y-%m-%d %H:%M UTC") if report_dt else ts
        upd_text = decision.summary or item["description"] or item["title"]

        if decision.action == "update" and decision.event_id:
            existing = cur.execute(
                "SELECT event_id, severity FROM events WHERE event_id = ? AND status = 'active'",
                (decision.event_id,),
            ).fetchone()
            if existing:
                new_sev = max(int(existing["severity"] or 3), int(decision.severity or 3))
                cur.execute(
                    "UPDATE events SET severity = ?, last_updated = ? WHERE event_id = ?",
                    (new_sev, upd_time, existing["event_id"]),
                )
                cur.execute(
                    "INSERT INTO updates (event_id, time, text, source, url) VALUES (?, ?, ?, ?, ?)",
                    (existing["event_id"], upd_time, upd_text, item["source"], item["url"]),
                )
                conn.commit()
                upd_count += 1
                continue

        # Crea nuovo evento
        event_id = f"evt_{uuid.uuid4().hex[:10]}"
        country = decision.country or "Unknown"
        country_iso = (decision.country_iso or "UNK").upper()[:3]
        location_name = decision.location_name or country
        category = decision.category or "conflict"
        severity = int(decision.severity or 3)
        title = decision.title or item["title"]

        if item.get("lat") and item.get("lon"):
            lat, lon = float(item["lat"]), float(item["lon"])
        else:
            lat, lon = geocode(conn, location_name, country)

        cur.execute("""
            INSERT INTO events (
                event_id, country, country_iso, category, title, location_name,
                lat, lon, severity, status, embedding, created_at, last_updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
        """, (
            event_id, country, country_iso, category, title, location_name,
            lat, lon, severity, json.dumps(emb), upd_time, upd_time
        ))
        cur.execute(
            "INSERT INTO updates (event_id, time, text, source, url) VALUES (?, ?, ?, ?, ?)",
            (event_id, upd_time, upd_text, item["source"], item["url"]),
        )
        conn.commit()
        new_count += 1

    print(f"[DONE] Nuovi: {new_count} | Aggiornati: {upd_count} | Ignorati: {ign_count}")
    export_json(conn)
    conn.close()


if __name__ == "__main__":
    main()
