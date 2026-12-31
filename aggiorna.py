import os
import json
import base64
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from google import genai

client = genai.Client()

DB_FILE = "crisi.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HumanitarianOSINT/1.0"
}

def decode_url(b64_str):
    return base64.b64decode(b64_str).decode("utf-8")

def load_db():
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"processed_ids": [], "events": []}

def save_db(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def fetch_reliefweb_rss():
    url = decode_url("aHR0cHM6Ly9yZWxpZWZ3ZWIuaW50L3VwZGF0ZXMvcnNzLnhtbA==")
    try:
        res = requests.get(url, headers=HEADERS, timeout=15)
        res.raise_for_status()
        root = ET.fromstring(res.content)
        items = []
        for item in root.findall(".//item")[:20]:
            guid = item.findtext("guid") or item.findtext("link") or ""
            title = item.findtext("title") or ""
            link = item.findtext("link") or ""
            pub_date = item.findtext("pubDate") or ""
            items.append({
                "source_id": f"rw_{guid.split('/')[-1]}",
                "source": "ReliefWeb (UN OCHA)",
                "title": title,
                "url": link,
                "date": pub_date
            })
        print(f"ReliefWeb RSS: fetched {len(items)} items.")
        return items
    except Exception as e:
        print("ReliefWeb RSS error:", e)
        return []

def fetch_gdacs():
    url = decode_url("aHR0cHM6Ly93d3cuZ2RhY3Mub3JnL2dkYWNzYXBpL2FwaS9ldmVudHMvZ2V0ZXZlbnRsaXN0L1NFQVJDSA==")
    try:
        res = requests.get(url, headers=HEADERS, timeout=15)
        res.raise_for_status()
        data = res.json()
        items = []
        for feat in data.get("features", [])[:15]:
            props = feat.get("properties", {})
            geom = feat.get("geometry", {}).get("coordinates", [0, 0])
            items.append({
                "source_id": f"gdacs_{props.get('eventid')}_{props.get('episodeid')}",
                "source": "GDACS (Disaster Alert)",
                "title": f"{props.get('name')} - {props.get('description')}",
                "url": props.get("url", {}).get("report", ""),
                "lat": geom[1],
                "lon": geom[0],
                "date": props.get("fromdate", "")
            })
        print(f"GDACS: fetched {len(items)} items.")
        return items
    except Exception as e:
        print("GDACS error:", e)
        return []

def main():
    db = load_db()
    processed = set(db["processed_ids"])
    raw_items = fetch_reliefweb_rss() + fetch_gdacs()
    
    new_items = [i for i in raw_items if i["source_id"] not in processed]
    
    if not new_items:
        print("No new reports found.")
        return

    active_events_summary = [
        {"event_id": e["event_id"], "title": e["title"], "country": e["country"]}
        for e in db["events"][:50]
    ]

    prompt = f"""
    You are an OSINT analyst specializing strictly in REAL-WORLD HUMANITARIAN EMERGENCIES.
    Analyze these NEW REPORTS and compare them with ACTIVE EVENTS.
    
    ACTIVE EVENTS:
    {json.dumps(active_events_summary, ensure_ascii=False)}
    
    NEW REPORTS:
    {json.dumps(new_items, ensure_ascii=False)}
    
    ADMISSION CRITERIA (ZERO TOLERANCE):
    Accept ONLY events causing immediate physical danger or acute suffering to civilians:
    - Active armed conflicts, bombings, attacks on civilians, sieges.
    - Major natural disasters with real humanitarian impact (severe earthquakes, floods, cyclones, volcanic eruptions, extreme drought).
    - Acute health emergencies (active epidemics, cholera, Ebola) or severe famine/malnutrition.
    - Sudden mass displacement and refugee crises.
    
    MANDATORY EXCLUSION ("action": "ignore") FOR EVERYTHING ELSE, including:
    - Political statements, verbal condemnations, institutional press releases, generic appeals, or conferences.
    - Renewals, amendments, or terminations of UN/peacekeeping mandates (e.g., UNIFIL), diplomatic resolutions, negotiations, or official visits.
    - Periodic statistical reports, economic analyses, funding pledges, tenders, training courses, or staff appointments.
    - Minor natural events (low-magnitude earthquakes or weather advisories with no civilian impact).
    
    POSSIBLE ACTIONS:
    1. "ignore": If the report falls under the exclusions above.
    2. "update": If it relates to an active crisis already listed in ACTIVE EVENTS (same country and same emergency). Provide the existing "event_id" and write a concise, factual update in English (max 2 sentences).
    3. "new": Only if it is a new real humanitarian emergency on the ground. Generate a unique "event_id" (e.g., "evt_1001"), write a clear factual title in English, a concise summary in English (max 3 sentences), specify the country in English, exact geographic coordinates ("lat", "lon") of the affected area, and severity from 1 to 5.
    
    Return ONLY a valid JSON array with this exact structure, no markdown or extra text:
    [
      {{
        "action": "new" | "update" | "ignore",
        "event_id": "existing_or_new_id",
        "title": "Factual title in English",
        "country": "Country Name",
        "lat": 12.34,
        "lon": 56.78,
        "severity": 4,
        "summary": "Factual summary in English",
        "source": "Source Name",
        "url": "original_link"
      }}
    ]
    """

    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt
        )
        clean_json = response.text.strip().removeprefix("```json").removesuffix("```").strip()
        results = json.loads(clean_json)
        
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        kept_count = 0
        
        for res in results:
            if res["action"] == "update":
                for ev in db["events"]:
                    if ev["event_id"] == res["event_id"]:
                        ev["updates"].insert(0, {
                            "time": now_str,
                            "text": res["summary"],
                            "source": res["source"],
                            "url": res["url"]
                        })
                        ev["last_updated"] = now_str
                        kept_count += 1
                        break
            elif res["action"] == "new":
                db["events"].insert(0, {
                    "event_id": res["event_id"],
                    "title": res["title"],
                    "country": res["country"],
                    "lat": res["lat"],
                    "lon": res["lon"],
                    "severity": res["severity"],
                    "last_updated": now_str,
                    "updates": [{
                        "time": now_str,
                        "text": res["summary"],
                        "source": res["source"],
                        "url": res["url"]
                    }]
                })
                kept_count += 1

        for item in new_items:
            processed.add(item["source_id"])
        db["processed_ids"] = list(processed)[-2000:]
        db["events"] = db["events"][:150]
        
        save_db(db)
        print(f"Processed {len(new_items)} reports: {kept_count} real crises kept, {len(new_items) - kept_count} ignored.")
        
    except Exception as e:
        print("Gemini processing error:", e)

if __name__ == "__main__":
    main()

