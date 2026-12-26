"""Collecte les offres (API Jooble et flux RSS/Atom de sources.json) et écrit offres.json."""
import datetime as dt, email.utils, html, json, os, re, urllib.request
import xml.etree.ElementTree as ET

VILLES = ["Dakar","Diamniadio","Pikine","Guédiawaye","Rufisque","Thiès","Mbour","Saly","Saint-Louis",
          "Kaolack","Ziguinchor","Touba","Diourbel","Louga","Fatick","Kolda","Tambacounda","Kédougou",
          "Matam","Kaffrine","Sédhiou","Richard-Toll"]
CONTRATS = {"Stage": r"\b(stage|stagiaire|internship)\b", "Alternance": r"\b(alternance|apprentissage)\b",
            "CDD": r"\bcdd\b|durée déterminée", "CDI": r"\bcdi\b|durée indéterminée",
            "Freelance": r"\bfreelance\b", "Intérim": r"\bint[ée]rim"}
MODES = {"Télétravail": r"télétravail|full remote", "Hybride": r"\bhybride\b", "Sur site": r"\bsur site\b|présentiel"}
ARNAQUE = r"frais (de |d['’])?(dossier|inscription|formation)|orange money|western union|moneygram|envoyez.{0,30}(argent|fcfa)"
AILLEURS = r"\b(france|togo|lom[ée]|b[ée]nin|cotonou|c[ôo]te d.ivoire|abidjan|mali|bamako|guin[ée]e|conakry|burkina|ouagadougou|niger|niamey|cameroun|douala|maroc|casablanca|paris|lyon)\b"

def texte(brut):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(brut or "")))).strip()

def champ(item, *noms):
    for nom in noms:
        for e in item:
            if e.tag.split("}")[-1].lower() == nom.lower():
                if nom == "link" and e.get("href"):
                    if e.get("rel", "alternate") == "alternate": return e.get("href").strip()
                    continue
                if (e.text or "").strip(): return e.text.strip()
    return ""

def trouve(regles, t):
    return next((k for k, r in regles.items() if re.search(r, t, re.I)), None)

def date_iso(s):
    for f in (email.utils.parsedate_to_datetime, lambda x: dt.datetime.fromisoformat(x.replace("Z", "+00:00"))):
        try: return f(s).date().isoformat()
        except Exception: pass
    return None

def lire(source, xml):
    offres = []
    for item in ET.fromstring(xml).iter():
        if item.tag.split("}")[-1] not in ("item", "entry"): continue
        titre, url = texte(champ(item, "title"))[:190], champ(item, "link")
        if not titre or not url.startswith("https://"): continue
        desc = texte(champ(item, "encoded", "content", "description", "summary"))[:6000]
        tout = f"{titre} {desc}"
        if re.search(ARNAQUE, tout, re.I): continue
        ville = next((v for v in VILLES if re.search(rf"\b{v}\b", tout, re.I)), None)
        pays = re.search(r"s[ée]n[ée]gal", tout, re.I)
        if source.get("filtrer_senegal", True) and not (ville or pays): continue
        date = date_iso(champ(item, "pubDate", "published", "updated", "date"))
        if date and (dt.date.today() - dt.date.fromisoformat(date)).days > 30: continue
        offres.append({"titre": titre, "url": url, "description": desc,
            "entreprise": texte(champ(item, "company", "organization")) or source.get("entreprise", ""),
            "contrat": trouve(CONTRATS, tout), "mode": trouve(MODES, tout),
            "lieu": ville or ("Sénégal" if pays else None), "date": date, "source": source["nom"]})
    return offres

def lire_jooble(source, donnees):
    offres = []
    for j in donnees.get("jobs") or []:
        titre, url = texte(j.get("title"))[:190], str(j.get("link") or "")
        if not titre or not url.startswith("https://"): continue
        desc = texte(j.get("snippet"))[:600]
        tout = f"{titre} {desc} {j.get('type') or ''}"
        if re.search(ARNAQUE, tout, re.I): continue
        lieu = texte(j.get("location"))
        # Jooble classe parfois des postes étrangers en « Sénégal » : on exige une ville sénégalaise.
        # Saint-Louis est ignorée ici car ce nom existe aussi en France.
        ville = next((v for v in VILLES if v != "Saint-Louis" and re.search(rf"\b{v}\b", f"{titre} {lieu} {desc}", re.I)), None)
        if not ville or re.search(AILLEURS, f"{titre} {lieu}", re.I): continue
        date = str(j.get("updated") or "")[:10]
        try:
            if (dt.date.today() - dt.date.fromisoformat(date)).days > 30: continue
        except ValueError: date = None
        offres.append({"titre": titre, "url": url, "description": desc,
            "entreprise": texte(j.get("company")), "contrat": trouve(CONTRATS, tout),
            "mode": trouve(MODES, tout), "lieu": ville, "date": date,
            "source": source["nom"]})
    return offres

def jooble(source):
    cle = os.environ.get("JOOBLE_KEY", "").strip()
    if not cle: raise RuntimeError("secret JOOBLE_KEY absent")
    offres = []
    for mot in source["recherches"]:
        corps = json.dumps({"keywords": mot, "location": source["lieu"]}).encode()
        req = urllib.request.Request(f"https://{source['domaine']}/api/{cle}", data=corps,
            headers={"Content-Type": "application/json", "User-Agent": "TalentSora-Collecteur/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r: offres += lire_jooble(source, json.load(r))
    return offres

def main():
    with open("sources.json", encoding="utf-8") as f: sources = json.load(f)
    toutes, vues, journal = [], set(), []
    for s in sources:
        try:
            if s.get("type") == "jooble":
                trouvees = jooble(s)
            else:
                req = urllib.request.Request(s["url"], headers={"User-Agent": "TalentSora-Collecteur/1.0"})
                with urllib.request.urlopen(req, timeout=30) as r: trouvees = lire(s, r.read(3_000_000))
            if not s.get("actif"):
                journal.append(f"TEST  {s['nom']} : flux lisible, {len(trouvees)} offre(s), non collectée (actif=false)"); continue
            for o in trouvees:
                if o["url"].lower() not in vues: vues.add(o["url"].lower()); toutes.append(o)
            journal.append(f"OK    {s['nom']} : {len(trouvees)} offre(s)")
        except Exception as e:
            journal.append(f"ECHEC {s['nom']} : {e}")
    toutes.sort(key=lambda o: o["date"] or "", reverse=True)
    with open("offres.json", "w", encoding="utf-8") as f:
        json.dump({"genere_le": dt.datetime.now(dt.timezone.utc).isoformat(), "offres": toutes[:300]}, f, ensure_ascii=False, indent=1)
    print("\n".join(journal or ["Aucune source dans sources.json"]))
    with open("historique.txt", "a", encoding="utf-8") as f:
        f.write(f"--- {dt.date.today()} ({len(toutes)} offres)\n" + "\n".join(journal) + "\n")

if __name__ == "__main__": main()
