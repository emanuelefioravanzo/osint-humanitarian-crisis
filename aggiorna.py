import os
import json
import base64
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from google import genai

# Inizializza il nuovo client ufficiale Google GenAI (legge GEMINI_API_KEY in automatico)
client = genai.Client()

DB_FILE = "crisi.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OSINTCrisisMonitor/1.0"
}

# Parole chiave di esclusione immediata (titoli burocratici/amministrativi)
EXCLUDE_KEYWORDS = [
    "press release", "statement", "remarks", "speech", "mandate",
    "appointment", "appoints", "resignation", "commemoration",
    "international day", "world day", "workshop", "webinar",
    "conference", "symposium", "annual report", "donor", "pledge",
    "funding", "contribution", "grant", "vacancy", "job", "training",
    "comunicato stampa", "dichiarazione", "mandato", "nomina"
]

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

def is_bureaucratic_noise(title):
    title_lower = title.lower()
    return any(kw in title_lower for kw in EXCLUDE_KEYWORDS)

def fetch_reliefweb_rss():
    url = decode_url("aHR0cHM6Ly9yZWxpZWZ3ZWIuaW50L3VwZGF0ZXMvcnNzLnhtbA==")
    try:
        res = requests.get(url, headers=HEADERS, timeout=15)
        res.raise_for_status()
        root = ET.fromstring(res.content)
        items = []
        for item in root.findall(".//item")[:15]:
            guid = item.findtext("guid") or item.findtext("link") or ""
            title = item.findtext("title") or ""
            link = item.findtext("link") or ""
            pub_date = item.findtext("pubDate") or ""
            items.append({
                "source_id": f"rw_{guid.split('/')[-1]}",
                "source": "ReliefWeb (ONU)",
                "title": title,
                "url": link,
                "date": pub_date
            })
        print(f"ReliefWeb RSS: trovati {len(items)} elementi.")
        return items
    except Exception as e:
        print("Errore ReliefWeb RSS:", e)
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
    raw_items = fetch_reliefweb_rss() + fetch_gdacs()
    print(f"Totale elementi grezzi scaricati: {len(raw_items)}")

    unseen_items = [i for i in raw_items if i["source_id"] not in processed]
    if not unseen_items:
        print("Nessuna novità trovata.")
        return

    # Pre-filtro locale: scarta subito il rumore burocratico evidente
    candidate_items = []
    skipped_count = 0
    for item in unseen_items:
        if item["source"].startswith("ReliefWeb") and is_bureaucratic_noise(item["title"]):
            processed.add(item["source_id"])
            skipped_count += 1
        else:
            candidate_items.append(item)

    if skipped_count:
        print(f"Pre-filtro: scartati {skipped_count} elementi non pertinenti.")

    if not candidate_items:
        db["processed_ids"] = list(processed)[-2000:]
        save_db(db)
        print("Nessuna potenziale crisi umanitaria da analizzare.")
        return

    active_events_summary = [
        {"event_id": e["event_id"], "title": e["title"], "country": e["country"]}
        for e in db["events"][:50]
    ]

    prompt = f"""
    Sei un analista OSINT specializzato ESCLUSIVAMENTE in crisi umanitarie attive.
    Analizza le NUOVE SEGNALAZIONI e confrontale con gli EVENTI GIÀ ATTIVI.

    EVENTI GIÀ ATTIVI:
    {json.dumps(active_events_summary, ensure_ascii=False)}

    NUOVE SEGNALAZIONI:
    {json.dumps(candidate_items, ensure_ascii=False)}

    CRITERI DI FILTRAGGIO TASSATIVI:
    - INCLUDI SOLO reali crisi umanitarie ed emergenze sul campo: conflitti armati, attacchi a civili, sfollamenti di massa, carestie, crisi alimentari acute, epidemie/emergenze sanitarie, disastri naturali gravi (terremoti, alluvioni, cicloni, siccità estrema, eruzioni, frane).
    - ESCLUDI SEMPRE E OMETTI COMPLETAMENTE dall'output tutto ciò che NON è una crisi umanitaria attiva, tra cui:
      * cessazione, scadenza o rinnovo di mandati;
      * dichiarazioni politiche, diplomatiche o istituzionali;
      * comunicati stampa generici, discorsi, interviste;
      * nomine, dimissioni, cambi di leadership;
      * appelli ai donatori, stanziamenti di fondi, accordi di finanziamento;
      * conferenze, workshop, giornate mondiali, commemorazioni, report annuali o burocratici.

    REGOLE DI OUTPUT:
    1. Se una segnalazione NON è una crisi umanitaria attiva secondo i criteri sopra, IGNORALA completamente (non inserirla nell'array JSON).
    2. Se riguarda una crisi già presente in EVENTI GIÀ ATTIVI (stesso paese e stessa crisi/disastro), impostala come "update" indicando l'"event_id" esistente e scrivi un breve aggiornamento in italiano (max 2 frasi).
    3. Se è una nuova crisi umanitaria reale, impostala come "new", genera un "event_id" univoco (es. "evt_1001"), traduci e sintetizza il titolo in italiano, scrivi un riassunto in italiano (max 3 frasi), indica il paese, le coordinate geografiche (lat, lon) del luogo colpito e la gravità da 1 (bassa) a 5 (critica).
    4. Se NESSUNA segnalazione supera il filtro, restituisci esattamente un array vuoto: []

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
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt
        )
        clean_json = response.text.strip().removeprefix("```json").removesuffix("```").strip()
        results = json.loads(clean_json)

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        added_or_updated = 0

        for res in results:
            action = res.get("action")
            if action == "update":
                for ev in db["events"]:
                    if ev["event_id"] == res["event_id"]:
                        ev["updates"].insert(0, {
                            "time": now_str,
                            "text": res["summary"],
                            "source": res["source"],
                            "url": res["url"]
                        })
                        ev["last_updated"] = now_str
                        added_or_updated += 1
                        break
            elif action == "new":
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
                added_or_updated += 1

        for item in candidate_items:
            processed.add(item["source_id"])
        db["processed_ids"] = list(processed)[-2000:]
        db["events"] = db["events"][:150]

        save_db(db)
        print(f"Completato: analizzate {len(candidate_items)} segnalazioni, salvate {added_or_updated} crisi/aggiornamenti.")

    except Exception as e:
        print("Errore elaborazione Gemini:", e)

if __name__ == "__main__":
    main()

