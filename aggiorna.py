import os
import json
import base64
import requests
from datetime import datetime, timezone
import google.generativeai as genai

genai.configure(api_key=os.environ["GEMINI_API_KEY"])
model = genai.GenerativeModel("gemini-2.5-flash")

DB_FILE = "crisi.json"
RELIEFWEB_APPNAME = "osint-mappa-crisi-it"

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

def fetch_reliefweb():
    base_url = decode_url("aHR0cHM6Ly9hcGkucmVsaWVmd2ViLmludC92MS9yZXBvcnRz")
    url = f"{base_url}?appname={RELIEFWEB_APPNAME}&limit=15&preset=latest"
    try:
        res = requests.get(url, timeout=15).json()
        items = []
        for item in res.get("data", []):
            fields = item.get("fields", {})
            items.append({
                "source_id": f"rw_{item['id']}",
                "source": "ReliefWeb (ONU)",
                "title": fields.get("title", ""),
                "url": fields.get("url", ""),
                "date": fields.get("date", {}).get("created", "")
            })
        print(f"ReliefWeb: trovati {len(items)} elementi.")
        return items
    except Exception as e:
        print("Errore ReliefWeb:", e)
        return []

def fetch_gdacs():
    url = decode_url("aHR0cHM6Ly93d3cuZ2RhY3Mub3JnL2dkYWNzYXBpL2FwaS9ldmVudHMvZ2V0ZXZlbnRsaXN0L01BUA==")
    try:
        res = requests.get(url, timeout=15).json()
        items = []
        for feat in res.get("features", [])[:15]:
            props = feat.get("properties", {})
            geom = feat.get("geometry", {}).get("coordinates", [0, 0])
            items.append({
                "source_id": f"gdacs_{props.get('eventid')}_{props.get('episodeid')}",
                "source": "GDACS (Disastri)",
                "title": f"{props.get('name')} - {props.get('description')}",
                "url": props.get("url", {}).get("report", ""),
                "lat": geom[1],
                "lon": geom[0],
                "date": props.get("fromdate", "")
            })
        print(f"GDACS: trovati {len(items)} elementi.")
        return items
    except Exception as e:
        print("Errore GDACS:", e)
        return []

def main():
    db = load_db()
    processed = set(db["processed_ids"])
    raw_items = fetch_reliefweb() + fetch_gdacs()
    new_items = [i for i in raw_items if i["source_id"] not in processed]
    
    if not new_items:
        print("Nessuna novità trovata.")
        return

    active_events_summary = [
        {"event_id": e["event_id"], "title": e["title"], "country": e["country"]}
        for e in db["events"][:30]
    ]

    prompt = f"""
    Sei un analista OSINT di crisi umanitarie. Analizza queste NUOVE SEGNALAZIONI e confrontale con gli EVENTI GIÀ ATTIVI.
    
    EVENTI GIÀ ATTIVI:
    {json.dumps(active_events_summary, ensure_ascii=False)}
    
    NUOVE SEGNALAZIONI:
    {json.dumps(new_items, ensure_ascii=False)}
    
    REGOLE RIGIDE:
    1. Se una nuova segnalazione riguarda un evento già presente in EVENTI GIÀ ATTIVI (stesso paese e stessa crisi/disastro), NON creare un nuovo evento: impostala come "update" indicando l'"event_id" esistente e scrivi un breve aggiornamento in italiano (max 2 frasi).
    2. Se è una crisi nuova, impostala come "new", genera un "event_id" univoco (es. "evt_1001"), traduci e sintetizza il titolo in italiano, scrivi un riassunto in italiano (max 3 frasi), indica il paese, le coordinate geografiche (lat, lon) del luogo colpito e la gravità da 1 (bassa) a 5 (critica).
    
    Restituisci SOLO un array JSON valido con questa struttura esatta, senza markdown o altro testo:
    [
      {{
        "action": "new",
        "event_id": "id_esistente_o_nuovo",
        "title": "Titolo in italiano",
        "country": "Paese",
        "lat": 12.34,
        "lon": 56.78,
        "severity": 3,
        "summary": "Riassunto o testo aggiornamento in italiano",
        "source": "Nome fonte",
        "url": "link_originale"
      }}
    ]
    """

    try:
        response = model.generate_content(prompt)
        clean_json = response.text.strip().removeprefix("```json").removesuffix("```").strip()
        results = json.loads(clean_json)
        
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        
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

        for item in new_items:
            processed.add(item["source_id"])
        db["processed_ids"] = list(processed)[-2000:]
        db["events"] = db["events"][:150]
        
        save_db(db)
        print(f"Aggiornamento completato: elaborate {len(new_items)} segnalazioni.")
        
    except Exception as e:
        print("Errore elaborazione Gemini:", e)

if __name__ == "__main__":
    main()
